from astrbot_plugin_x_tweet.collage import layout_for


def test_collage_layouts() -> None:
    assert (layout_for(2).columns, layout_for(2).rows) == (2, 1)
    three = layout_for(3)
    assert (three.columns, three.rows) == (2, 2)
    assert three.cells[0].row_span == 2
    assert [(c.row, c.col) for c in three.cells] == [(0, 0), (0, 1), (1, 1)]
    assert (layout_for(4).columns, layout_for(4).rows) == (2, 2)
    assert [(c.row, c.col) for c in layout_for(4).cells] == [(0, 0), (0, 1), (1, 0), (1, 1)]
    assert (layout_for(5).columns, layout_for(5).rows) == (3, 2)
    assert (layout_for(6).columns, layout_for(6).rows) == (3, 2)
    assert (layout_for(9).columns, layout_for(9).rows) == (3, 3)
