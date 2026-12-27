import math

import pytest

from ai_rd.regression import fit


@pytest.mark.parametrize(
    ("family", "relation"),
    [
        ("linear", lambda x: 5 - 2.5 * x),
        ("quadratic", lambda x: -2 + 3 * x - 0.25 * x**2),
        ("square-root", lambda x: 1.75 + 2.3 * math.sqrt(x)),
    ],
)
def test_exact_relationships_at_unseen_inputs(family, relation):
    xs = [0, 1, 2, 4, 7, 11, 25]
    model = fit(family, xs, [relation(x) for x in xs])
    for x in (0.25, 3.5, 8.2, 36):
        assert model.predict(x) == pytest.approx(relation(x), abs=1e-11)


def test_noisy_least_squares_optima():
    # The residuals [-1, 3, -3, 1] have zero dot product with 1, x and x².
    xs = [0, 1, 2, 3]
    noise = [-1, 3, -3, 1]
    for family, curvature in [("linear", 0), ("quadratic", 2)]:
        ys = [4 - x + curvature * x**2 + n for x, n in zip(xs, noise)]
        model = fit(family, xs, ys)
        assert model.predict(4) == pytest.approx(16 * curvature, abs=1e-12)
    model = fit("square-root", [x**2 for x in xs], [4 - x + n for x, n in zip(xs, noise)])
    assert model.predict(16) == pytest.approx(0, abs=1e-12)


def test_quadratic_with_large_input_offset():
    xs = [1e12 + v for v in range(5)]
    model = fit("quadratic", xs, [2, 3, 6, 11, 18])
    assert model.predict(1e12 + 2.5) == pytest.approx(8.25)


def test_large_target_offset_does_not_shift_representable_predictions():
    # The intercept at x=1.5 is halfway between two representable floats.
    xs = [0.0, 1.0, 2.0, 3.0]
    ys = [1e16 + 2 * x for x in xs]
    for family in ("linear", "quadratic"):
        model = fit(family, xs, ys)
        assert [model.predict(x) for x in xs] == ys
        assert model.predict(5) == 1e16 + 10


def test_finite_large_input_differences_during_fit_and_prediction():
    for xs in ([-1.7e308, 1e308, 1.4e308, 1.7e308], [0, 5e307, 1e308]):
        model = fit("linear", xs, [x / 1e308 for x in xs])
        assert model.predict(-1.7e308) == pytest.approx(-1.7)


@pytest.mark.parametrize(
    ("family", "xs", "ys", "message"),
    [
        ("linear", [], [], "paired"),
        ("linear", [1, 2], [3], "paired"),
        ("linear", [2, 2], [1, 2], "distinct"),
        ("linear", [2, 3], [1, math.inf], "finite"),
        ("quadratic", [1, 2, 2], [1, 2, 3], "distinct"),
        ("quadratic", [0, 1e-16, 1], [1, 2, 3], "ill-conditioned"),
        ("square-root", [-1, 1], [0, 1], "nonnegative"),
        ("unsupported", [1, 2], [1, 2], "unknown"),
    ],
)
def test_invalid_fits(family, xs, ys, message):
    with pytest.raises(ValueError, match=message):
        fit(family, xs, ys)


def test_invalid_prediction_domain_and_overflow():
    model = fit("square-root", [0, 1], [1, 2])
    with pytest.raises(ValueError, match="nonnegative"):
        model.predict(-1)
    with pytest.raises(ValueError, match="finite"):
        model.predict(math.nan)
    with pytest.raises(ValueError, match="range"):
        fit("quadratic", [0, 1, 2], [0, 1, 4]).predict(1e200)
    with pytest.raises(ValueError, match="range"):
        fit("linear", [0.0, 1.0], [1e308, 1.5e308]).predict(2)
