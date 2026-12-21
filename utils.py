import re

_POSITIVE_INT = re.compile(r'\d+(\.0+)?', re.ASCII)


def parse_positive_int(value):
    """Convierte a int un entero positivo (>= 1) escrito como "2", "02", "2.0", "2.00".

    Devuelve None si no es valido: "", "0", "-2", "2.5", "abc", "1e3", None.
    No usa float.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not _POSITIVE_INT.fullmatch(text):
        return None
    number = int(text.split('.')[0])
    return number if number >= 1 else None
