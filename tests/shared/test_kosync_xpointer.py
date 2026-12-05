"""KOReader XPointer ↔ web reader unit, through an EPUB build's position map."""
from shared.kosync.xpointer import unit_to_xpointer, xpointer_to_unit

MAP = [
    [{'tag': 'h1', 'index': 1, 'unit': None}, {'tag': 'figure', 'index': 1, 'unit': None},
     {'tag': 'p', 'index': 1, 'unit': 'u7-0'}, {'tag': 'p', 'index': 2, 'unit': 'u7-1'},
     {'tag': 'ul', 'index': 1, 'unit': 'u7-2'}, {'tag': 'p', 'index': 3, 'unit': None}],
    [{'tag': 'h1', 'index': 1, 'unit': None}, {'tag': 'p', 'index': 1, 'unit': 'u8-0'},
     {'tag': 'p', 'index': 2, 'unit': 'u8-1'}, {'tag': 'table', 'index': 1, 'unit': 'u8-2'}],
]


def test_xpointer_round_trip():
    for unit in ('u7-0', 'u7-2', 'u8-1', 'u8-2'):
        xpointer, _ = unit_to_xpointer(unit, MAP)
        assert xpointer_to_unit(xpointer, MAP) == unit, xpointer


def test_text_paragraph_pointer_shape_and_percentage():
    assert unit_to_xpointer('u7-0', MAP) == ('/body/DocFragment[1]/body/p[1]/text().0', 0.0)
    assert unit_to_xpointer('u8-1', MAP) == ('/body/DocFragment[2]/body/p[2]/text().0', 4 / 6)
    assert unit_to_xpointer('u8-2', MAP)[0] == '/body/DocFragment[2]/body/table'
    assert unit_to_xpointer('u9-9', MAP) is None


def test_xpointer_inside_illustration_maps_to_first_unit():
    assert xpointer_to_unit('/body/DocFragment[1]/body/figure/img.0', MAP) == 'u7-0'
    assert xpointer_to_unit('/body/DocFragment[1]/body/h1/text().3', MAP) == 'u7-0'
    assert xpointer_to_unit('/body/DocFragment[2]', MAP) == 'u8-0'


def test_non_unit_element_maps_to_preceding_unit():
    assert xpointer_to_unit('/body/DocFragment[1]/body/p[3]/text().0', MAP) == 'u7-2'


def test_xpointer_with_text_offset_and_nested_path():
    assert xpointer_to_unit('/body/DocFragment[2]/body/p[2]/em/text().5', MAP) == 'u8-1'
    assert xpointer_to_unit('/body/DocFragment[1]/body/ul/li[2]/text().1', MAP) == 'u7-2'


def test_malformed_or_out_of_range_xpointer_is_none():
    for bad in ('', 'nonsense', '/body/DocFragment[9]/body/p[1]', '/body/DocFragment[0]/body/p',
                '/body/DocFragment[1]/body/p[99]/text().0', None, 42):
        assert xpointer_to_unit(bad, MAP) is None, bad
