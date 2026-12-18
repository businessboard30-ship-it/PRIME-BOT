from modules import clone_table_move as tm


def test_parse_default_tables():
    assert tm.parse_moves("1:8:11") == [(1, 8, 11, tm.DEFAULT_TABLES)]


def test_parse_custom_and_bad():
    out = tm.parse_moves("5:12:11:discord_a,discord_b; junk ; 7:3:3; x:1:2")
    assert out == [(5, 12, 11, ("discord_a", "discord_b"))]


def test_parse_empty():
    assert tm.parse_moves("") == []
    assert tm.parse_moves(None) == []
