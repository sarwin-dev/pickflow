import re
import json
import os
from flask import Blueprint, render_template, session, redirect, url_for, request, jsonify
from werkzeug.security import generate_password_hash
from extensions import db
from models import User, CabinetType, PartTemplate, Part, WarehouseConfig, Color, Inventory, ShoppingListItem, Loss, WorkOrder, OrderItem, PickItem
from routes.auth import admin_required

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')

@admin_bp.route('/')
@admin_required
def index():
    return render_template('admin/index.html')

# ============================================
# USERS
# ============================================

@admin_bp.route('/users')
@admin_required
def users():
    all_users = User.query.all()
    return render_template('admin/users.html', users=all_users)

@admin_bp.route('/users/create', methods=['GET', 'POST'])
@admin_required
def create_user():
    error = None
    if request.method == 'POST':
        name = ' '.join(request.form['name'].strip().split()).title()
        email = request.form['email']
        password = request.form['password']
        role = request.form['role']
        existing = User.query.filter_by(email=email).first()
        if existing:
            error = 'A user with that email already exists'
        else:
            new_user = User(
                name=name,
                email=email,
                password=generate_password_hash(password),
                role=role
            )
            db.session.add(new_user)
            db.session.commit()
            return redirect(url_for('admin.users'))
    return render_template('admin/create_user.html', error=error)

@admin_bp.route('/users/edit/<int:user_id>', methods=['GET', 'POST'])
@admin_required
def edit_user(user_id):
    user = User.query.get(user_id)
    if session['user_role'] == 'supervisor' and user.role == 'admin':
        return redirect(url_for('admin.users'))
    error = None
    if request.method == 'POST':
        user.name = ' '.join(request.form['name'].strip().split()).title()
        user.email = request.form['email']
        if user.role != 'admin':
            user.role = request.form['role']
        new_password = request.form.get('password')
        if new_password:
            user.password = generate_password_hash(new_password)
        db.session.commit()
        return redirect(url_for('admin.users'))
    return render_template('admin/edit_user.html', user=user, error=error)

@admin_bp.route('/users/delete/<int:user_id>')
@admin_required
def delete_user(user_id):
    user = User.query.get(user_id)
    if user:
        db.session.delete(user)
        db.session.commit()
    return redirect(url_for('admin.users'))

# ============================================
# CABINET TYPES
# ============================================

@admin_bp.route('/cabinets')
@admin_required
def cabinets():
    from sqlalchemy import case
    all_cabinets = CabinetType.query.order_by(
        CabinetType.color,
        case((CabinetType.height == None, 0), else_=1),
        CabinetType.height,
        CabinetType.width
    ).all()
    color_map = {c.name: c.hex_code for c in Color.query.all()}
    return render_template('admin/cabinets.html', cabinets=all_cabinets, color_map=color_map)

@admin_bp.route('/cabinets/create', methods=['GET', 'POST'])
@admin_required
def create_cabinet():
    error = None
    if request.method == 'POST':
        cabinet_code = request.form['code'].strip()
        cabinet_name = ' '.join(re.sub(r'([a-zA-Z])(\d)', r'\1 \2', request.form['name'].strip()).split()).title()
        cabinet_color = request.form.get('color') or None
        existing = CabinetType.query.filter(
            CabinetType.code == cabinet_code,
            CabinetType.color == cabinet_color
        ).first()
        if existing:
            error = f'Cabinet "{cabinet_code}" with color "{cabinet_color or "No color"}" already exists.'
        else:
            new_cabinet = CabinetType(
                code=cabinet_code,
                name=cabinet_name,
                width=request.form['width'],
                height=request.form.get('height') or None,
                color=cabinet_color,
                is_custom=True if request.form.get('is_custom') else False
            )
            db.session.add(new_cabinet)
            db.session.commit()
            return redirect(url_for('admin.cabinet_parts', cabinet_id=new_cabinet.id))
    colors = Color.query.order_by(Color.name).all()
    return render_template('admin/create_cabinet.html', error=error, colors=colors)

@admin_bp.route('/cabinets/edit/<int:cabinet_id>', methods=['GET', 'POST'])
@admin_required
def edit_cabinet(cabinet_id):
    cabinet = CabinetType.query.get(cabinet_id)
    if request.method == 'POST':
        cabinet.code = request.form['code'].strip()
        cabinet.name = ' '.join(re.sub(r'([a-zA-Z])(\d)', r'\1 \2', request.form['name'].strip()).split()).title()
        cabinet.width = request.form['width']
        cabinet.height = request.form.get('height') or None
        cabinet.color = request.form.get('color') or None
        cabinet.is_custom = True if request.form.get('is_custom') else False
        db.session.commit()
        return redirect(url_for('admin.cabinets'))
    colors = Color.query.order_by(Color.name).all()
    return render_template('admin/edit_cabinet.html', cabinet=cabinet, colors=colors)

@admin_bp.route('/cabinets/<int:cabinet_id>/parts', methods=['GET', 'POST'])
@admin_required
def cabinet_parts(cabinet_id):
    cabinet = CabinetType.query.get(cabinet_id)
    config = WarehouseConfig.query.first()
    if request.method == 'POST':
        selected_ids = request.form.getlist('part_ids')
        for part_id in selected_ids:
            existing = PartTemplate.query.filter_by(cabinet_type_id=cabinet_id, part_id=int(part_id)).first()
            if not existing:
                quantity = request.form.get(f'quantity_{part_id}', 1)
                cart = request.form.get(f'cart_{part_id}', 1)
                is_optional = False
                db.session.add(PartTemplate(
                    cabinet_type_id=cabinet_id,
                    part_id=int(part_id),
                    quantity=int(quantity),
                    cart=int(cart),
                    is_optional=is_optional,
                ))
        db.session.commit()
        return redirect(url_for('admin.cabinet_parts', cabinet_id=cabinet_id))
    from sqlalchemy import cast, Integer, nullslast
    templates = PartTemplate.query.join(Part).filter(
        PartTemplate.cabinet_type_id == cabinet_id
    ).order_by(
        nullslast(cast(Part.active_aisle, Integer)),
        nullslast(cast(Part.active_bay, Integer)),
        nullslast(cast(Part.active_shelf, Integer)),
        nullslast(cast(Part.active_location, Integer))
    ).all()
    used_part_ids = {t.part_id for t in templates}
    all_parts = Part.query.filter(Part.id.notin_(used_part_ids)).order_by(Part.name).all()
    if cabinet.color:
        available_parts = [p for p in all_parts if not any(p.name.endswith(c.name) for c in Color.query.all()) or p.name.endswith(cabinet.color)]
    else:
        available_parts = all_parts
    return render_template('admin/cabinet_parts.html',
                           cabinet=cabinet,
                           parts=templates,
                           available_parts=available_parts,
                           config=config)

@admin_bp.route('/cabinets/delete/<int:cabinet_id>')
@admin_required
def delete_cabinet(cabinet_id):
    cabinet = CabinetType.query.get(cabinet_id)
    if cabinet:
        db.session.delete(cabinet)
        db.session.commit()
    return redirect(url_for('admin.cabinets'))

@admin_bp.route('/cabinets/<int:cabinet_id>/parts/edit/<int:part_id>', methods=['POST'])
@admin_required
def edit_part(cabinet_id, part_id):
    template = PartTemplate.query.get(part_id)
    if template:
        template.quantity = int(request.form['quantity'])
        template.cart = int(request.form['cart'])
        template.is_optional = True if request.form.get('is_optional') else False
        part = template.part
        part.active_aisle = request.form.get('active_aisle') or None
        part.active_bay = request.form.get('active_bay') or None
        part.active_shelf = request.form.get('active_shelf') or None
        part.active_location = request.form.get('active_location') or None
        db.session.commit()
    return redirect(url_for('admin.cabinet_parts', cabinet_id=cabinet_id))

@admin_bp.route('/cabinets/<int:cabinet_id>/parts/delete/<int:part_id>')
@admin_required
def delete_part(cabinet_id, part_id):
    template = PartTemplate.query.get(part_id)
    if template:
        db.session.delete(template)
        db.session.commit()
    return redirect(url_for('admin.cabinet_parts', cabinet_id=cabinet_id))

# ============================================
# WAREHOUSE CONFIG
# ============================================

@admin_bp.route('/warehouse', methods=['GET', 'POST'])
@admin_required
def warehouse_config():
    config = WarehouseConfig.query.first()
    if request.method == 'POST':
        config.name = request.form['name']
        config.total_aisles = int(request.form['total_aisles'])
        config.total_bays = int(request.form['total_bays'])
        config.total_shelves = int(request.form['total_shelves'])
        config.total_locations = int(request.form['total_locations'])
        config.active_shelves = int(request.form['active_shelves'])

        if config.active_shelves >= config.total_shelves:
            flash('Active shelves must be less than total shelves. You need at least 1 overflow shelf.', 'error')
            return redirect(url_for('admin.warehouse_config'))

        config.max_cart_slots = int(request.form.get('max_cart_slots', 24))
        config.total_carts = int(request.form.get('total_carts', 1))
        config.label_aisle = request.form.get('label_aisle', 'Aisle')
        config.label_bay = request.form.get('label_bay', 'Bay')
        config.label_shelf = request.form.get('label_shelf', 'Shelf')
        config.label_location = request.form.get('label_location', 'Location')
        config.prefix_aisle = request.form.get('prefix_aisle', 'A')
        config.prefix_bay = request.form.get('prefix_bay', 'B')
        config.prefix_shelf = request.form.get('prefix_shelf', 'S')
        config.prefix_location = request.form.get('prefix_location', 'L')
        from datetime import datetime
        config.updated_at = datetime.utcnow()
        db.session.commit()
        return redirect(url_for('admin.warehouse_config'))
    return render_template('admin/warehouse_config.html', config=config)

# ============================================
# PARTS MASTER
# ============================================

@admin_bp.route('/parts')
@admin_required
def parts():
    all_parts = Part.query.order_by(Part.name).all()
    config = WarehouseConfig.query.first()
    return render_template('admin/parts.html', parts=all_parts, config=config)

@admin_bp.route('/parts/create', methods=['GET', 'POST'])
@admin_required
def create_part():
    error = None
    if request.method == 'POST':
        raw = request.form['name'].strip()
        base_name = ' '.join(re.sub(r'([a-zA-Z])(\d)', r'\1 \2', raw).split()).title()
        color = request.form.get('color', '').strip()
        name = f'{base_name} {color}'.strip() if color else base_name
        aisle = request.form.get('active_aisle') or None
        bay = request.form.get('active_bay') or None
        shelf = request.form.get('active_shelf') or None
        location = request.form.get('active_location') or None
        existing_name = Part.query.filter(Part.name.ilike(name)).first()
        existing_loc = Part.query.filter_by(
            active_aisle=aisle, active_bay=bay,
            active_shelf=shelf, active_location=location
        ).first() if aisle and bay and shelf else None
        if existing_name:
            error = f'A part named "{name}" already exists'
        elif existing_loc:
            error = f'Location already used by "{existing_loc.name}"'
        else:
            new_part = Part(
                name=name,
                active_aisle=aisle,
                active_bay=bay,
                active_shelf=shelf,
                active_location=location,
            )
            db.session.add(new_part)
            db.session.commit()
            return redirect(url_for('admin.parts'))
    config = WarehouseConfig.query.first()
    colors = Color.query.order_by(Color.name).all()
    return render_template('admin/create_part.html', error=error, config=config, colors=colors)

@admin_bp.route('/parts/edit/<int:part_id>', methods=['GET', 'POST'])
@admin_required
def edit_part_master(part_id):
    part = Part.query.get_or_404(part_id)
    colors = Color.query.order_by(Color.name).all()
    selected_color = max((c.name for c in colors if part.name.endswith(c.name)), key=len, default='')
    base_name = part.name[:-len(selected_color)].strip() if selected_color else part.name
    error = None
    if request.method == 'POST':
        raw = request.form['name'].strip()
        base_name = ' '.join(re.sub(r'([a-zA-Z])(\d)', r'\1 \2', raw).split()).title()
        selected_color = request.form.get('color', '').strip()
        name = f'{base_name} {selected_color}'.strip() if selected_color else base_name
        existing = Part.query.filter(Part.id != part_id, Part.name.ilike(name)).first()
        if existing:
            error = f'A part named "{name}" already exists'
        else:
            part.name = name
            db.session.commit()
            return redirect(url_for('admin.parts'))
    return render_template('admin/create_part.html', error=error, colors=colors,
                           part=part, base_name=base_name, selected_color=selected_color)

@admin_bp.route('/parts/delete/<int:part_id>')
@admin_required
def delete_part_master(part_id):
    part = Part.query.get(part_id)
    if part:
        db.session.delete(part)
        db.session.commit()
    return redirect(url_for('admin.parts'))

# ============================================
# COLORS
# ============================================

@admin_bp.route('/colors')
@admin_required
def colors():
    all_colors = Color.query.order_by(Color.name).all()
    return render_template('admin/colors.html', colors=all_colors)

@admin_bp.route('/colors/create', methods=['POST'])
@admin_required
def create_color():
    name = ' '.join(request.form['name'].strip().split()).title()
    hex_code = request.form.get('hex_code') or None
    existing = Color.query.filter(Color.name.ilike(name)).first()
    if not existing:
        new_color = Color(name=name, hex_code=hex_code)
        db.session.add(new_color)
        db.session.commit()
    return redirect(url_for('admin.colors'))

@admin_bp.route('/colors/delete/<int:color_id>')
@admin_required
def delete_color(color_id):
    color = Color.query.get(color_id)
    if color:
        db.session.delete(color)
        db.session.commit()
    return redirect(url_for('admin.colors'))

@admin_bp.route('/demo')
@admin_required
def demo():
    seed_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'demo_seed.json')
    has_seed = os.path.exists(seed_path)
    return render_template('admin/demo.html', has_seed=has_seed)


@admin_bp.route('/demo/clear-all', methods=['POST'])
@admin_required
def demo_clear_all():
    db.session.execute(db.text("""
        TRUNCATE TABLE pick_items, order_items, work_orders,
                       shopping_list, losses, inventory, login_log,
                       part_templates, parts, cabinet_types,
                       colors, warehouse_config
        RESTART IDENTITY CASCADE
    """))
    db.session.execute(db.text("DELETE FROM users WHERE id != :admin_id"), {"admin_id": session['user_id']})
    db.session.commit()
    return jsonify({'ok': True})


@admin_bp.route('/demo/reset', methods=['POST'])
@admin_required
def demo_reset():
    seed_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'demo_seed.json')
    if not os.path.exists(seed_path):
        return jsonify({'error': 'demo_seed.json not found. Run export_demo_seed.py first.'}), 400

    with open(seed_path) as f:
        seed = json.load(f)

    # Limpiar en orden (foreign keys)
    Inventory.query.delete()
    PartTemplate.query.delete()
    Part.query.delete()
    CabinetType.query.delete()
    Color.query.delete()
    db.session.commit()

    # Restaurar Colors
    for c in seed['colors']:
        db.session.add(Color(name=c['name'], hex_code=c.get('hex_code')))
    db.session.flush()

    # Restaurar Parts
    part_map = {}
    for p in seed['parts']:
        obj = Part(
            name=p['name'], is_shared=p['is_shared'],
            active_aisle=p.get('active_aisle'), active_bay=p.get('active_bay'),
            active_shelf=p.get('active_shelf'), active_location=p.get('active_location'),
        )
        db.session.add(obj)
        db.session.flush()
        part_map[p['name']] = obj.id

    # Restaurar CabinetTypes + PartTemplates
    for ct in seed['cabinet_types']:
        obj = CabinetType(
            code=ct['code'], name=ct['name'],
            width=ct['width'], height=ct.get('height'),
            color=ct.get('color'), is_custom=ct.get('is_custom', False),
        )
        db.session.add(obj)
        db.session.flush()
        for pt in ct.get('part_templates', []):
            part_id = part_map.get(pt['part_name'])
            if part_id:
                db.session.add(PartTemplate(
                    cabinet_type_id=obj.id, part_id=part_id,
                    quantity=pt['quantity'], cart=pt['cart'],
                    is_optional=pt.get('is_optional', False),
                ))

    # Restaurar Warehouse Config
    if seed.get('warehouse_config'):
        from models import WarehouseConfig
        wc = WarehouseConfig.query.first()
        if not wc:
            cfg = seed['warehouse_config']
            db.session.add(WarehouseConfig(
                name=cfg.get('name', 'My Warehouse'),
                total_aisles=cfg['total_aisles'], total_bays=cfg['total_bays'],
                total_shelves=cfg['total_shelves'], total_locations=cfg['total_locations'],
                active_shelves=cfg['active_shelves'], max_cart_slots=cfg.get('max_cart_slots', 24),
                label_aisle=cfg.get('label_aisle', 'Aisle'), label_bay=cfg.get('label_bay', 'Bay'),
                label_shelf=cfg.get('label_shelf', 'Shelf'), label_location=cfg.get('label_location', 'Location'),
                prefix_aisle=cfg.get('prefix_aisle', 'A'), prefix_bay=cfg.get('prefix_bay', 'B'),
                prefix_shelf=cfg.get('prefix_shelf', 'S'), prefix_location=cfg.get('prefix_location', 'L'),
                total_carts=cfg.get('total_carts', 1),
            ))

    # Restaurar registros activos
    active_count = 0
    for r in seed.get('active_inventory', []):
        part_id = part_map.get(r['part_name'])
        if part_id:
            db.session.add(Inventory(
                part_id=part_id,
                aisle=r['aisle'], bay=r['bay'],
                shelf=r['shelf'], location=r['location'],
                quantity=r['quantity'],
                min_quantity=r.get('min_quantity', 100),
                is_active=True,
            ))
            active_count += 1

    db.session.commit()

    return jsonify({
        'colors': len(seed['colors']),
        'cabinet_types': len(seed['cabinet_types']),
        'parts': len(seed['parts']),
        'active_records': active_count,
    })



@admin_bp.route('/demo/generate-order', methods=['POST'])
@admin_required
def demo_generate_order():
    import random

    # Word pools for generating subdivision-style job names (Southern US style)
    nature  = ['Silver', 'Copper', 'Iron', 'Cedar', 'Oak', 'Maple', 'Pine',
               'Willow', 'Sage', 'Amber', 'Golden', 'Granite', 'Jasper',
               'Laurel', 'Timber', 'Aspen', 'Birch', 'Magnolia', 'Pecan',
               'Palmetto', 'Hickory', 'Sycamore', 'Chestnut', 'Cottonwood']
    terrain = ['Ridge', 'Canyon', 'Trail', 'Bluff', 'Brook', 'Creek', 'Valley',
               'Glen', 'Cove', 'Hollow', 'Meadow', 'Springs', 'Crossing',
               'Landing', 'Bend', 'Estates', 'Heights', 'Hills', 'Falls',
               'Branch', 'Preserve', 'Chase', 'Pointe', 'Reserve', 'Run']

    # Keep generating names until we find one not already used
    existing_names = {o.job_name for o in WorkOrder.query.with_entities(WorkOrder.job_name).all()}
    for _ in range(50):
        job_name = f"{random.choice(nature)} {random.choice(terrain)}"
        if job_name not in existing_names:
            break

    # Lot: 3-digit number (100–999)
    lot_number = str(random.randint(100, 999))

    # Order number: "XXX.Y" — unique, Y is 0–9
    existing_orders = {o.order_number for o in WorkOrder.query.with_entities(WorkOrder.order_number).all()}
    for _ in range(200):
        order_number = f"{random.randint(100, 999)}.{random.randint(0, 9)}"
        if order_number not in existing_orders:
            break

    # Cap count at max_cart_slots so the edit page never overflows one cart
    from models import WarehouseConfig
    wc = WarehouseConfig.query.first()
    max_slots = wc.max_cart_slots if wc else 24

    # Build a map of color_name -> [cabinet_types] using only colors that actually have cabinets
    all_colors = Color.query.all()
    if not all_colors:
        return jsonify({'error': 'No colors found. Load demo data first.'}), 400

    color_cabinet_map = {}
    for c in all_colors:
        # Case-insensitive match to handle any capitalization differences in the DB
        cabs = CabinetType.query.filter(
            db.func.lower(CabinetType.color) == c.name.lower()
        ).all()
        if cabs:
            color_cabinet_map[c] = cabs

    if not color_cabinet_map:
        return jsonify({'error': 'No cabinet types with color assigned. Load demo data first.'}), 400

    # Pick a random color that actually has cabinets
    color = random.choice(list(color_cabinet_map.keys()))
    cabinets = color_cabinet_map[color]

    count = random.randint(min(8, max_slots), max_slots)
    chosen = random.choices(cabinets, k=count)

    # Get the admin user to assign as creator
    admin_user = User.query.filter_by(role='admin').first()

    wo = WorkOrder(
        order_number=order_number,
        job_name=job_name,
        lot_number=lot_number,
        color_id=color.id,
        status='pending',
        created_by=admin_user.id,
    )
    db.session.add(wo)
    db.session.flush()

    # All items on cart 1, sequential slots — count is already capped at max_slots above
    for slot, cabinet in enumerate(chosen, 1):
        db.session.add(OrderItem(
            work_order_id=wo.id,
            cabinet_type_id=cabinet.id,
            slot=slot,
            cart=1,
        ))

    db.session.commit()
    return jsonify({
        'success': True,
        'order_number': order_number,
        'job_name': job_name,
        'lot_number': lot_number,
        'color': color.name,
        'cabinets': count,
    })


@admin_bp.route('/demo/clear-orders', methods=['POST'])
def demo_clear_orders():
    # Verifica permisos (sin usar admin_required que usa redirect)
    if 'user_id' not in session or session['user_role'] != 'admin':
        return jsonify({'error': 'unauthorized'}), 403

    try:
        # Primero borra todos los PickItem (porque dependen de OrderItem)
        db.session.query(PickItem).delete()
        # Luego borra todos los OrderItem (porque dependen de WorkOrder)
        db.session.query(OrderItem).delete()
        # Finalmente borra todas las órdenes de trabajo
        deleted = db.session.query(WorkOrder).delete()
        db.session.commit()

        return jsonify({
            'success': True,
            'deleted': deleted,
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'error': str(e),
        }), 500

@admin_bp.route('/demo/simulate-orders', methods=['POST'])
def demo_simulate_orders():
    if 'user_id' not in session or session['user_role'] != 'admin':
        return jsonify({'error': 'unauthorized'}), 403

    import random
    from datetime import datetime, timedelta

    data = request.get_json()
    months = int(data.get('months', 1))
    if months < 1 or months > 12:
        return jsonify({'error': 'Months must be 1-12'}), 400

    config = WarehouseConfig.query.first()
    if not config:
        return jsonify({'error': 'Warehouse not configured'}), 400

    cabinets = CabinetType.query.all()
    if not cabinets:
        return jsonify({'error': 'No cabinet types configured'}), 400

    colors = Color.query.all()
    if not colors:
        return jsonify({'error': 'No colors configured'}), 400

    max_slots = config.max_cart_slots if config else 24
    gabinetes_por_orden = random.randint(round(max_slots * 0.75), max_slots)
    monthly_cabinets = random.randint(300, 600)
    ordenes_por_mes = max(1, monthly_cabinets // gabinetes_por_orden)
    orders_this_period = ordenes_por_mes * months

    order_dates = []
    now = datetime.utcnow()
    for _ in range(orders_this_period):
        random_days_back = random.randint(0, max(1, months * 30 - 1))
        date = now - timedelta(days=random_days_back)
        order_dates.append(date)

    total_parts_consumed = 0
    orders_created = 0

    try:
        simulated_orders = WorkOrder.query.filter(WorkOrder.order_number.like('SIM-%')).all()
        for order in simulated_orders:
            for item in order.items:
                PickItem.query.filter_by(order_item_id=item.id).delete()
            OrderItem.query.filter_by(work_order_id=order.id).delete()
        WorkOrder.query.filter(WorkOrder.order_number.like('SIM-%')).delete()
        db.session.flush()

        for order_date in order_dates:
            order_number = f"SIM-{order_date.strftime('%Y%m%d')}-{random.randint(10000, 99999)}"
            job_name = f"Simulated-{order_date.strftime('%m%d')}-{random.randint(100, 999)}"
            color = random.choice(colors)

            num_cabinets = random.randint(round(gabinetes_por_orden * 0.75), gabinetes_por_orden)
            selected_cabinets = random.sample(cabinets, min(num_cabinets, len(cabinets)))

            order = WorkOrder(
                order_number=order_number,
                job_name=job_name,
                color_id=color.id,
                status='completed',
                created_by=session.get('user_id', 1),
                created_at=order_date,
                updated_at=order_date,
                is_simulated=False
            )
            db.session.add(order)
            db.session.flush()

            for slot, cabinet in enumerate(selected_cabinets, 1):
                item = OrderItem(
                    work_order_id=order.id,
                    cabinet_type_id=cabinet.id,
                    slot=slot,
                    cart=1
                )
                db.session.add(item)
                db.session.flush()

                for part_template in cabinet.parts:
                    qty_to_consume = part_template.quantity
                    total_parts_consumed += qty_to_consume

                    overflow_records = Inventory.query.filter(
                        Inventory.part_id == part_template.part_id,
                        Inventory.is_active == False,
                        Inventory.quantity > 0
                    ).order_by(Inventory.id).all()

                    for record in overflow_records:
                        if qty_to_consume <= 0:
                            break
                        consume = min(qty_to_consume, record.quantity)
                        record.quantity -= consume
                        qty_to_consume -= consume
                        if record.quantity <= 0:
                            db.session.delete(record)

            orders_created += 1

        db.session.commit()
        return jsonify({
            'success': True,
            'orders_created': orders_created,
            'total_parts_consumed': total_parts_consumed
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/demo/clear-simulated-orders', methods=['POST'])
def demo_clear_simulated_orders():
    if 'user_id' not in session or session['user_role'] != 'admin':
        return jsonify({'error': 'unauthorized'}), 403

    try:
        # Busca órdenes simuladas
        simulated = WorkOrder.query.filter(WorkOrder.order_number.like('SIM-%')).all()
        count = len(simulated)

        for order in simulated:
            # Elimina picks de los items
            PickItem.query.filter(
                PickItem.order_item_id.in_(
                    db.session.query(OrderItem.id).filter_by(work_order_id=order.id)
                )
            ).delete()
            # Elimina items
            OrderItem.query.filter_by(work_order_id=order.id).delete()
            # Elimina orden
            db.session.delete(order)

        db.session.commit()
        return jsonify({
            'success': True,
            'orders_deleted': count
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/setup-wizard', methods=['POST'])
@admin_required
def setup_wizard():
    data = request.get_json() or {}
    name = (data.get('company_name') or '').strip() or None

    try:
        total_aisles = int(data.get('total_aisles', 6))
        total_bays = int(data.get('total_bays', 35))
        total_shelves = int(data.get('total_shelves', 6))
        active_shelves = int(data.get('active_shelves', 2))
        total_locations = int(data.get('total_locations', 4))

        if active_shelves >= total_shelves:
            return jsonify({'error': 'Active shelves must be less than total shelves. You need at least 1 overflow shelf.'}), 400

        if total_locations < 1 or total_locations > 9:
            return jsonify({'error': 'Locations per shelf must be between 1 and 9'}), 400

        warehouse_config = WarehouseConfig.query.first()

        if warehouse_config:
            warehouse_config.name = name
            warehouse_config.total_aisles = total_aisles
            warehouse_config.total_bays = total_bays
            warehouse_config.total_shelves = total_shelves
            warehouse_config.active_shelves = active_shelves
            warehouse_config.total_locations = total_locations
        else:
            warehouse_config = WarehouseConfig(
                name=name,
                total_aisles=total_aisles,
                total_bays=total_bays,
                total_shelves=total_shelves,
                active_shelves=active_shelves,
                total_locations=total_locations
            )
            db.session.add(warehouse_config)

        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400


@admin_bp.route('/parts/swap', methods=['POST'])
@admin_required
def swap_parts_locations():
    from datetime import datetime

    data = request.get_json()
    part_id_a = data.get('part_id_a')
    part_id_b = data.get('part_id_b')

    if not part_id_a or not part_id_b:
        return jsonify({'error': 'Missing part IDs'}), 400

    # Buscar registros Inventory activos de ambas partes
    record_a = Inventory.query.filter_by(part_id=part_id_a, is_active=True).first()
    record_b = Inventory.query.filter_by(part_id=part_id_b, is_active=True).first()

    if not record_a or not record_b:
        return jsonify({'error': 'One or both parts do not have an active location assigned'}), 400

    # Guardar ubicaciones originales
    a_aisle, a_bay, a_shelf, a_location = record_a.aisle, record_a.bay, record_a.shelf, record_a.location
    b_aisle, b_bay, b_shelf, b_location = record_b.aisle, record_b.bay, record_b.shelf, record_b.location

    try:
        # Buffer NULL para A (evita conflictos temporales)
        record_a.aisle = None
        record_a.bay = None
        record_a.shelf = None
        record_a.location = None
        db.session.flush()

        # B ocupa la posición original de A
        record_b.aisle = a_aisle
        record_b.bay = a_bay
        record_b.shelf = a_shelf
        record_b.location = a_location
        db.session.flush()

        # A ocupa la posición original de B
        record_a.aisle = b_aisle
        record_a.bay = b_bay
        record_a.shelf = b_shelf
        record_a.location = b_location
        db.session.flush()

        # Actualizar Part.active_* para ambas partes
        part_a = Part.query.get(part_id_a)
        part_b = Part.query.get(part_id_b)

        if part_a:
            part_a.active_aisle = record_a.aisle
            part_a.active_bay = record_a.bay
            part_a.active_shelf = record_a.shelf
            part_a.active_location = record_a.location

        if part_b:
            part_b.active_aisle = record_b.aisle
            part_b.active_bay = record_b.bay
            part_b.active_shelf = record_b.shelf
            part_b.active_location = record_b.location

        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

# ============================================
# LOGIN HISTORY
# ============================================

@admin_bp.route('/login-history')
@admin_required
def login_history():
    from models import LoginLog, User
    logs = LoginLog.query.order_by(LoginLog.logged_in_at.desc()).limit(100).all()
    return render_template('admin/login_history.html', logs=logs)
