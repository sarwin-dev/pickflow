import re
import random
from flask import Blueprint, render_template, session, redirect, url_for, request, flash, jsonify
from extensions import db
from models import Inventory, WarehouseConfig, Part, ReceivingLog
from datetime import datetime
from routes.inventory import build_part_item
from sqlalchemy import case, cast, func, Integer
from utils import parse_positive_int
from routes.auth import warehouse_supervisor_required

receiving_bp = Blueprint('receiving', __name__, url_prefix='/receiving')

def receiving_context(form=None):
    """Contexto unico de la pagina de Receiving (lo usan index() y receive())."""
    return dict(
        config=WarehouseConfig.query.first(),
        parts=Part.query.order_by(Part.name).all(),
        pending=session.get('pending_receive'),
        records=ReceivingLog.query.order_by(ReceivingLog.received_at.asc()).limit(50).all(),
        form=form or {},
    )


def _int_col(column):
    # texto -> entero en SQL ('02' y '2' son iguales); si no es numerico ('L01', '', NULL) da NULL
    return case((column.op('~')(r'^\s*\d+\s*$'), cast(func.trim(column), Integer)), else_=None)


def find_occupied_location(aisle, bay, shelf, location, exclude_part_id=None):
    """Registro con cajas (quantity > 0) en esa ubicacion, de cualquier parte salvo exclude_part_id."""
    query = Inventory.query.filter(
        _int_col(Inventory.aisle) == aisle,
        _int_col(Inventory.bay) == bay,
        _int_col(Inventory.shelf) == shelf,
        _int_col(Inventory.location) == location,
        Inventory.quantity > 0,
    )
    if exclude_part_id is not None:
        query = query.filter(Inventory.part_id != exclude_part_id)
    return query.first()


@receiving_bp.route('/')
@warehouse_supervisor_required
def index():
    ctx = receiving_context()
    if not ctx['config']:
        flash('Warehouse is not configured yet. Load demo data or set up the warehouse first.', 'error')
        return redirect(url_for('dashboard'))
    return render_template('receiving/index.html', **ctx)

@receiving_bp.route('/receive', methods=['POST'])
@warehouse_supervisor_required
def receive():
    config = WarehouseConfig.query.first()
    if not config:
        flash('Warehouse is not configured yet. Load demo data or set up the warehouse first.', 'error')
        return redirect(url_for('dashboard'))

    def fail(message):
        # muestra el error y vuelve a pintar el formulario con lo que se lleno (sin redirect)
        flash(message, 'error')
        return render_template('receiving/index.html', **receiving_context(request.form))

    # Requiere part_id (seleccionado del autocomplete — no acepta part_name)
    part_id = parse_positive_int(request.form.get('part_id'))
    part = Part.query.get(part_id) if part_id else None
    if not part:
        return fail('Part not found. Please go to Admin → Parts to register it first.')

    quantity = parse_positive_int(request.form.get('quantity'))
    if quantity is None:
        return fail('Quantity must be a whole number of 1 or more (for example 12).')

    receiving_type = request.form.get('receiving_type', 'overflow')

    if receiving_type == 'direct':
        # la ubicacion sale de la ubicacion activa de la parte maestra
        aisle = parse_positive_int(part.active_aisle)
        bay = parse_positive_int(part.active_bay)
        shelf = parse_positive_int(part.active_shelf)
        location = parse_positive_int(part.active_location)
        if None in (aisle, bay, shelf, location):
            return fail(
                f'"{part.name}" has no valid active location. '
                f'Set it in Admin > Parts before receiving directly to active.'
            )
    else:
        # overflow normal - pide ubicacion nueva
        aisle = parse_positive_int(request.form.get('aisle'))
        if aisle is None:
            return fail('Aisle must be a whole number of 1 or more (for example 2).')
        bay = parse_positive_int(request.form.get('bay'))
        if bay is None:
            return fail('Bay must be a whole number of 1 or more (for example 3).')
        shelf = parse_positive_int(request.form.get('shelf'))
        if shelf is None:
            return fail('Shelf must be a whole number of 1 or more (for example 5).')
        location = parse_positive_int(request.form.get('location'))
        if location is None:
            return fail('Location is required and must be a whole number of 1 or more. '
                        'Please select a location from the grid.')

        # valida que el shelf este en el rango de overflow
        if shelf <= config.active_shelves:
            return fail(
                f'Shelf {shelf} is an active (pick) shelf. '
                f'Overflow boxes must go to shelves {config.active_shelves + 1}–{config.total_shelves}. '
                f'Use "Direct to Active" if this box goes straight to the pick shelf.'
            )
        if shelf > config.total_shelves:
            return fail(
                f'Shelf {shelf} does not exist. This warehouse has {config.total_shelves} shelves total '
                f'({config.active_shelves} active, {config.total_shelves - config.active_shelves} overflow).'
            )

    # una ubicacion solo admite UNA caja: rechaza si otra parte ya la ocupa
    # (en direct se excluye la misma parte, porque ahi se suma al registro existente)
    conflict = find_occupied_location(
        aisle, bay, shelf, location,
        exclude_part_id=part.id if receiving_type == 'direct' else None
    )
    if conflict:
        return fail(
            f'Location A{aisle:02d} B{bay:02d} S{shelf} L{location:02d} is already in use by '
            f'"{conflict.part.name}" ({conflict.quantity} units). Please choose a different location.'
        )

    # se guarda siempre como str(int): '2', nunca '02'
    s_aisle, s_bay, s_shelf, s_location = str(aisle), str(bay), str(shelf), str(location)

    if receiving_type == 'direct':
        # busca si ya hay un registro activo para esta parte
        existing = Inventory.query.filter_by(part_id=part.id, is_active=True).first()
        if existing:
            # suma la cantidad al registro activo existente
            existing.quantity += quantity
            existing.updated_at = datetime.now()
            existing.received_at = datetime.now()
        else:
            db.session.add(Inventory(
                part_id=part.id,
                aisle=s_aisle, bay=s_bay, shelf=s_shelf, location=s_location,
                quantity=quantity,
                is_active=True,
                received_at=datetime.now()
            ))
    else:
        # Crea nuevo registro (una location solo puede tener UNA caja)
        db.session.add(Inventory(
            part_id=part.id,
            aisle=s_aisle, bay=s_bay, shelf=s_shelf, location=s_location,
            quantity=quantity,
            is_active=False,  # overflow siempre es overflow
            received_at=datetime.now()
        ))

    # escribe en el log historico (se purga a los 7 dias)
    db.session.add(ReceivingLog(
        part_id=part.id,
        quantity=quantity,
        aisle=s_aisle,
        bay=s_bay,
        shelf=s_shelf,
        location=s_location,
        is_active=(receiving_type == 'direct'),
        received_by=session.get('user_id'),
    ))
    db.session.commit()
    return redirect(url_for('receiving.index'))

@receiving_bp.route('/pulldown/<int:record_id>', methods=['POST'])
@warehouse_supervisor_required
def pulldown(record_id):
    record = Inventory.query.get(record_id)
    if not record:
        next_url = request.form.get('next') or url_for('receiving.index')
        return redirect(next_url)

    part = Part.query.get(record.part_id)

    if part and part.active_aisle:
        # obtiene la cantidad de la caja de overflow que se va a bajar
        overflow_quantity = record.quantity

        # busca el registro en la active location (siempre existe para esta parte)
        active_record = Inventory.query.filter_by(
            part_id=part.id,
            aisle=part.active_aisle,
            bay=part.active_bay,
            shelf=part.active_shelf,
            location=part.active_location,
            is_active=True
        ).first()

        if active_record:
            # actualiza la cantidad en la active location (reemplaza o suma)
            active_record.quantity = overflow_quantity
            active_record.updated_at = datetime.now()
        else:
            # crea un nuevo registro en la active location (en caso de que no exista)
            active_record = Inventory(
                part_id=part.id,
                aisle=part.active_aisle,
                bay=part.active_bay,
                shelf=part.active_shelf,
                location=part.active_location,
                quantity=overflow_quantity,
                is_active=True,
                received_at=datetime.now()
            )
            db.session.add(active_record)

        # borra el registro de overflow (ya no existe esa caja en esa ubicación)
        db.session.delete(record)

        # desactiva is_on_hold si estaba marcada
        if part.is_on_hold:
            part.is_on_hold = False

        db.session.commit()
        if request.headers.get('HX-Request'):
            item = build_part_item(part)
            # Si ya no necesita pulldown y no hay búsqueda, eliminar tarjeta del DOM
            search = request.args.get('search', '')
            filter_mode = request.args.get('filter', '')
            show_all = request.args.get('show_all', '') == '1'
            if not item['needs_pulldown'] and not search and not filter_mode and not show_all:
                return '', 200
            return render_template('inventory/partials/part_card.html', item=item,
                                   search='', filter_mode='')
        flash(f'Box pulled down to active location A{part.active_aisle} B{part.active_bay} S{part.active_shelf}.', 'success')
    else:
        flash('Box cannot be pulled down. No active location defined for this part — set it in Admin > Parts.', 'error')

    next_url = request.form.get('next') or url_for('receiving.index')
    return redirect(next_url)


@receiving_bp.route('/demo-reset-min', methods=['POST'])
@warehouse_supervisor_required
def demo_reset_min():
    updated = Inventory.query.filter(Inventory.min_quantity != 100).update({'min_quantity': 100})
    db.session.commit()
    return jsonify({'updated': updated})


@receiving_bp.route('/demo-clear', methods=['POST'])
@warehouse_supervisor_required
def demo_clear():
    deleted = Inventory.query.filter_by(is_active=False).delete()
    db.session.commit()
    return jsonify({'deleted': deleted})


@receiving_bp.route('/demo-fill', methods=['POST'])
@warehouse_supervisor_required
def demo_fill():
    config = WarehouseConfig.query.first()
    if not config:
        return jsonify({'error': 'No warehouse config'}), 400

    parts = Part.query.all()
    if not parts:
        return jsonify({'error': 'No parts in system'}), 400

    # Ubicaciones libres en overflow
    occupied = set()
    for r in Inventory.query.filter_by(is_active=False).all():
        if r.aisle and r.bay and r.shelf:
            occupied.add((r.aisle, r.bay, r.shelf, r.location or ''))

    free_slots = []
    for aisle in range(1, config.total_aisles + 1):
        for bay in range(1, config.total_bays + 1):
            for shelf in range(config.active_shelves + 1, config.total_shelves + 1):
                # Determinar cuántas locations generar para este shelf
                locations_to_fill = config.total_locations if config.total_locations > 0 else 1

                for loc in range(1, locations_to_fill + 1):
                    key = (str(aisle), str(bay), str(shelf), str(loc))
                    if key not in occupied:
                        free_slots.append((str(aisle), str(bay), str(shelf), str(loc)))

    if not free_slots:
        return jsonify({'filled': 0, 'full': True})

    # Distribuir partes en round-robin shuffleado para que todas aparezcan
    random.shuffle(parts)
    part_cycle = (parts * (len(free_slots) // len(parts) + 1))[:len(free_slots)]
    random.shuffle(part_cycle)

    for (aisle, bay, shelf, loc), part in zip(free_slots, part_cycle):
        qty = random.choice([90, 100, 120])
        db.session.add(Inventory(
            part_id=part.id,
            aisle=aisle, bay=bay, shelf=shelf,
            location=loc,
            quantity=qty, is_active=False,
        ))

    db.session.commit()

    total_slots = config.total_aisles * config.total_bays * (config.total_shelves - config.active_shelves)
    if config.total_locations > 0:
        total_slots *= config.total_locations
    full = (len(occupied) + len(free_slots)) >= total_slots

    return jsonify({'filled': len(free_slots), 'full': full})


@receiving_bp.route('/free-locations')
@warehouse_supervisor_required
def free_locations():
    config = WarehouseConfig.query.first()
    if not config:
        return jsonify({'error': 'Warehouse not configured'}), 400

    # Calcula ubicaciones libres por aisle/bay en overflow
    aisles_data = []
    total_free = 0

    for aisle_num in range(1, config.total_aisles + 1):
        aisle_str = str(aisle_num)

        # Total posiciones en este aisle (solo overflow shelves)
        positions_per_aisle = config.total_bays * (config.total_shelves - config.active_shelves)
        if config.total_locations > 0:
            positions_per_aisle *= config.total_locations

        # Ocupadas en este aisle
        occupied_in_aisle = Inventory.query.filter(
            Inventory.is_active == False,
            Inventory.aisle == aisle_str,
            cast(Inventory.shelf, Integer) >= config.active_shelves + 1
        ).count()

        free_in_aisle = positions_per_aisle - occupied_in_aisle

        # Calcula por bay dentro de este aisle
        bays_data = []
        for bay_num in range(1, config.total_bays + 1):
            bay_str = str(bay_num)

            # Total posiciones en este bay
            positions_per_bay = (config.total_shelves - config.active_shelves)
            if config.total_locations > 0:
                positions_per_bay *= config.total_locations

            # Ocupadas en este bay
            occupied_in_bay = Inventory.query.filter(
                Inventory.is_active == False,
                Inventory.aisle == aisle_str,
                Inventory.bay == bay_str,
                cast(Inventory.shelf, Integer) >= config.active_shelves + 1
            ).count()

            free_in_bay = positions_per_bay - occupied_in_bay

            # Calcula por shelf dentro de este bay
            shelves_data = []
            for shelf_num in range(config.active_shelves + 1, config.total_shelves + 1):
                shelf_str = str(shelf_num)

                # Total posiciones en este shelf
                positions_per_shelf = config.total_locations if config.total_locations > 0 else 1

                # Obtiene las locations exactas ocupadas en este shelf
                occupied_records = Inventory.query.filter(
                    Inventory.is_active == False,
                    Inventory.aisle == aisle_str,
                    Inventory.bay == bay_str,
                    Inventory.shelf == shelf_str
                ).all()

                # Extrae los números de location reales ocupados
                occupied_locations = []
                for record in occupied_records:
                    if record.location:
                        try:
                            loc_num = int(record.location)
                            occupied_locations.append(loc_num)
                        except (ValueError, TypeError):
                            pass

                occupied_in_shelf = len(occupied_records)
                free_in_shelf = positions_per_shelf - occupied_in_shelf
                total_free += free_in_shelf

                shelves_data.append({
                    'shelf': shelf_num,
                    'free': free_in_shelf,
                    'occupied': occupied_in_shelf,
                    'total': positions_per_shelf,
                    'occupied_locations': sorted(occupied_locations)
                })

            bays_data.append({
                'bay': bay_num,
                'free': free_in_bay,
                'occupied': occupied_in_bay,
                'total': positions_per_bay,
                'shelves': shelves_data
            })

        aisles_data.append({
            'aisle': aisle_num,
            'free': free_in_aisle,
            'occupied': occupied_in_aisle,
            'total': positions_per_aisle,
            'bays': bays_data
        })

    return jsonify({
        'total_free': total_free,
        'aisles': aisles_data
    })