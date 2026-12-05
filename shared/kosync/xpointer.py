"""KOReader XPointer ↔ web reader unit, through a build's position map.

KOReader positions look like `/body/DocFragment[4]/body/p[12]/text().38`:
DocFragment[n] is the n-th spine item (chapter file), the first step under
`body` is a top-level element (`tag[k]`, k defaulting to 1). The position map
(shared/epub/builder.py) says which unit each top-level element is.
"""
import re
from typing import List, Optional, Tuple

_XPOINTER = re.compile(r'^/body/DocFragment\[(\d+)\](?:/body(?:/([a-zA-Z][a-zA-Z0-9]*)(?:\[(\d+)\])?)?)?')


def _units(position_map) -> List[Tuple[int, dict]]:
    return [(s, e) for s, entries in enumerate(position_map) for e in entries if e.get('unit')]


def xpointer_to_unit(xpointer, position_map) -> Optional[str]:
    if not isinstance(xpointer, str):
        return None
    match = _XPOINTER.match(xpointer)
    if not match or not 1 <= int(match[1]) <= len(position_map):
        return None
    entries = position_map[int(match[1]) - 1]
    with_units = [e for e in entries if e.get('unit')]
    if not with_units:
        return None
    if not match[2]:
        return with_units[0]['unit']
    tag, index = match[2].lower(), int(match[3] or 1)
    position = next((i for i, e in enumerate(entries) if e['tag'] == tag and e['index'] == index), None)
    if position is None:
        return None
    preceding = [e for e in entries[:position + 1] if e.get('unit')]
    return preceding[-1]['unit'] if preceding else with_units[0]['unit']


def unit_to_xpointer(unit_id: str, position_map) -> Optional[Tuple[str, float]]:
    """(XPointer, fraction of the book's units before this one), or None."""
    units = _units(position_map)
    for order, (spine, entry) in enumerate(units):
        if entry['unit'] == unit_id:
            path = f"/body/DocFragment[{spine + 1}]/body/{entry['tag']}[{entry['index']}]"
            if entry['tag'] == 'p':
                path += '/text().0'
            elif entry['index'] == 1 and not any(e['tag'] == entry['tag'] and e['index'] > 1
                                                 for e in position_map[spine]):
                path = path[:-3]  # a lone element: KOReader writes it without [1]
            return path, order / len(units)
    return None
