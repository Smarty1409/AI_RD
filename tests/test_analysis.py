import math

import pytest

from ai_rd.analysis import ColumnSummary, inspect_csv, load_pairs


def test_selected_pairs_and_sample_statistics(tmp_path):
    path = tmp_path / "pairs.csv"
    path.write_bytes(
        b'\xef\xbb\xbf y ,note,x\r\n3,"a,b",1\r\n\r\n1,"c",2\r\n2,d,3\r\n'
    )
    assert load_pairs(path, "x", "y") == ([1, 2, 3], [3, 1, 2])
    result = inspect_csv(path, "x", "y")
    assert result.rows == 3
    assert result.x == ColumnSummary("x", 1, 3, 2, 1)
    assert result.y == ColumnSummary("y", 1, 3, 2, 1)
    assert result.pearson_r == pytest.approx(-0.5)


@pytest.mark.parametrize(
    ("rows", "x_sd", "y_sd"),
    [
        ("1,2", None, None),
        ("1,1\n1,2\n1,3", 0, 1),
        ("1,5\n2,5\n3,5", 1, 0),
    ],
)
def test_undefined_statistics(tmp_path, rows, x_sd, y_sd):
    path = tmp_path / "constant.csv"
    path.write_text(f"x,y\n{rows}", encoding="utf-8")
    report = inspect_csv(path, "x", "y")
    assert report.pearson_r is None
    assert report.x.sample_stddev == x_sd
    assert report.y.sample_stddev == y_sd


@pytest.mark.parametrize("sign", [-1, 1])
def test_perfect_correlation_never_exceeds_unit_interval(tmp_path, sign):
    path = tmp_path / "linear.csv"
    rows = "".join(f"{i},{sign * i * 31 / 10}\n" for i in range(4))
    path.write_text("x,y\n" + rows, encoding="utf-8")
    r = inspect_csv(path, "x", "y").pearson_r
    assert -1 <= r <= 1
    assert r == pytest.approx(sign)


@pytest.mark.parametrize("scale", [1e-200, 1e200])
def test_correlation_is_scale_independent(tmp_path, scale):
    path = tmp_path / "scale.csv"
    rows = "".join(f"{i * scale},{-i * scale}\n" for i in range(1, 4))
    path.write_text("x,y\n" + rows, encoding="utf-8")
    report = inspect_csv(path, "x", "y")
    assert report.pearson_r == pytest.approx(-1)
    assert math.isclose(report.x.sample_stddev, scale)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "header"),
        (b"x,\n1,2", "non-empty"),
        (b"x,y, x\n1,2,3", "duplicate"),
        (b"x,z\n1,2", "'y' is missing"),
        (b"x,y\n\n", "no observations"),
        (b"x,y\n1", "line 2: expected 2 fields"),
        (b"x,y\n1,2,3", "found 3"),
        (b"x,y\n1,2\n3, ", "line 3, column 'y': missing value"),
        (b"x,y\nbad,2", "line 2, column 'x': expected a number"),
        (b"x,y\n1,nan", "finite number"),
        (b"x,y\n-inf,2", "finite number"),
        (b"x,y\n1,1e999", "finite number"),
        (b"x,y\n1,-1e-999", "underflow"),
        (b'x,y\n1,"2', "invalid CSV"),
        (b"x,y\n1,\xff", "UTF-8"),
        (b"x,y\n1.7e308,0\n-1.7e308,1", "rescale column"),
    ],
)
def test_invalid_inputs_fail_without_partial_results(tmp_path, data, message):
    path = tmp_path / "invalid.csv"
    path.write_bytes(data)
    with pytest.raises(ValueError, match=message):
        inspect_csv(path, "x", "y")


def test_axes_must_be_distinct(tmp_path):
    with pytest.raises(ValueError, match="distinct"):
        load_pairs(tmp_path / "unused.csv", "x", "x")


def test_row_limit_is_inclusive_and_never_silently_truncates(tmp_path):
    path = tmp_path / "large.csv"
    rows = "".join(f"{i},{2 * i}\n" for i in range(10_000))
    path.write_text("x,y\n" + rows, encoding="utf-8")
    report = inspect_csv(path, "x", "y")
    assert report.rows == 10_000
    assert report.x.mean == 4999.5
    assert report.pearson_r == pytest.approx(1)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("10000,20000\n")
    with pytest.raises(ValueError, match="10,000-row limit"):
        inspect_csv(path, "x", "y")
