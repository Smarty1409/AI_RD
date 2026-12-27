"""NN-001 Stage 1. Install the neural extra to run this module."""

import math

import pytest

np = pytest.importorskip("numpy")

from ai_rd.analysis import split_indices
from ai_rd.training import prepare_training


def test_known_split_uses_training_population_statistics_only():
    # Independent of the implementation: for 1..10 and seed 42 the training
    # inputs are 1, 2, 5, 6, 7, 10. Validation has 3, 9 and test has 4, 8.
    xs = list(range(1, 11))
    data = prepare_training(xs, [3 * v - 2 for v in xs])
    assert data.x_scaler.mean == pytest.approx(31 / 6)
    assert data.x_scaler.scale == pytest.approx(math.sqrt(329) / 6)
    assert data.y_scaler.mean == pytest.approx(13.5)
    assert data.y_scaler.scale == pytest.approx(3 * data.x_scaler.scale)
    for column in (data.train.x, data.train.y):
        assert column.shape == (6, 1)
        assert column.dtype == np.float64
        assert column.mean() == pytest.approx(0, abs=1e-14)
        assert column.std() == pytest.approx(1)
    expected = (np.array([[3.0], [9.0]]) - 31 / 6) / data.x_scaler.scale
    np.testing.assert_allclose(data.validation.x, expected)
    np.testing.assert_allclose(data.validation.y, expected)
    np.testing.assert_allclose(data.y_scaler.inverse(data.validation.y), [[7], [25]])


def test_test_labels_are_never_read():
    class GuardedTargets(list):
        def __getitem__(self, index):
            assert index not in (3, 7), "test target accessed"
            return super().__getitem__(index)

        def __iter__(self):
            raise AssertionError("full target scan")

    data = prepare_training(range(1, 11), GuardedTargets(range(1, 11)))
    assert data.y_scaler == data.x_scaler


def test_validation_outliers_cannot_change_training_statistics_or_arrays():
    xs = list(range(1, 11))
    ys = [v**2 for v in xs]
    baseline = prepare_training(xs, ys)
    # Preserve X ranks so membership is unchanged while measurements change.
    xs[2], xs[8] = 2.25, 9.75
    ys[2], ys[8] = -1e120, 1e120
    changed = prepare_training(xs, ys)
    assert changed.x_scaler == baseline.x_scaler
    assert changed.y_scaler == baseline.y_scaler
    np.testing.assert_array_equal(changed.train.x, baseline.train.x)
    np.testing.assert_array_equal(changed.train.y, baseline.train.y)
    assert not np.array_equal(changed.validation.y, baseline.validation.y)


@pytest.mark.parametrize("seed", [7, 19, 42, 73, 101])
def test_replicates_and_test_data_are_isolated(seed):
    xs = np.repeat(np.arange(100, dtype=float), 2)
    ys = np.arange(200, dtype=float)
    train, val, test = split_indices(xs.tolist(), seed)
    a = prepare_training(xs, ys, seed=seed)
    assert a.train.x.shape == (140, 1)
    assert a.validation.x.shape == (30, 1)
    for idx, pairs in ((train, a.train), (val, a.validation)):
        np.testing.assert_allclose(a.x_scaler.inverse(pairs.x)[:, 0], xs[idx], atol=1e-13)
        np.testing.assert_allclose(a.y_scaler.inverse(pairs.y)[:, 0], ys[idx], atol=1e-13)
        assert not set(xs[idx]).intersection(xs[test])
    xs[test] += 0.25
    ys[test] = np.nan
    b = prepare_training(xs, ys, seed=seed)
    assert a.x_scaler == b.x_scaler and a.y_scaler == b.y_scaler
    for left, right in ((a.train, b.train), (a.validation, b.validation)):
        np.testing.assert_array_equal(left.x, right.x)
        np.testing.assert_array_equal(left.y, right.y)


def test_arrays_detached_from_source_and_read_only():
    xs = np.arange(10, dtype=np.float32)
    ys = xs**2
    data = prepare_training(xs, ys)
    for pairs in (data.train, data.validation):
        for normalized, raw in ((pairs.x, xs), (pairs.y, ys)):
            assert not np.shares_memory(normalized, raw)
            assert not normalized.flags.writeable
            with pytest.raises(ValueError):
                normalized[0, 0] = 1.0
    assert not np.shares_memory(data.train.x, data.validation.x)
    assert not np.shares_memory(data.train.y, data.validation.y)


def test_constant_target_is_reversible_and_finite():
    data = prepare_training(range(10), [12.5] * 10)
    assert data.y_scaler.scale == 1
    np.testing.assert_array_equal(data.train.y, 0)
    np.testing.assert_array_equal(data.validation.y, 0)
    np.testing.assert_array_equal(data.y_scaler.inverse(data.train.y), 12.5)


@pytest.mark.parametrize("scale", [1e-200, 1e200])
def test_extreme_scales_and_large_offsets(scale):
    xs = np.arange(10, dtype=float)
    data = prepare_training(1e16 + 2 * xs, scale * (1 + xs))
    for column in (data.train.x, data.train.y):
        assert column.mean() == pytest.approx(0, abs=1e-14)
        assert column.std() == pytest.approx(1)
    values = np.array([[scale], [5 * scale]])
    restored = data.y_scaler.inverse(data.y_scaler.transform(values))
    np.testing.assert_allclose(restored, values, rtol=1e-13, atol=0)


@pytest.mark.parametrize(
    ("xs", "ys", "error"),
    [
        (range(10), range(9), "counts"),
        ([], [], "nonempty"),
        ([1.0] * 10, range(10), "distinct"),
        (np.ones((10, 2)), range(10), "column"),
        (range(10), np.ones((10, 2)), "column"),
        ([math.inf] + list(range(9)), range(10), "finite"),
        (range(10), [math.nan] + list(range(9)), "finite"),
    ],
)
def test_bad_development_data(xs, ys, error):
    with pytest.raises(ValueError, match=error):
        prepare_training(xs, ys)
