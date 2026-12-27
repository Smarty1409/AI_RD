"""Stage 3: analytical references, numerical checks and failure cases."""

import math
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from ai_rd.analysis import load_pairs
from ai_rd.gradient_check import GradientCheck, check_gradients
from ai_rd.neural import NN001, mean_squared_error
from ai_rd.training import prepare_training


def test_mse_matches_scalar_reference_and_does_not_square_in_integer_dtype():
    actual = np.array([[10], [2], [-3]], dtype=np.int16)
    predicted = np.array([[4], [2], [397]], dtype=np.int16)
    assert mean_squared_error(predicted, actual) == pytest.approx((36 + 400**2) / 3)
    assert mean_squared_error(actual, actual) == 0


def test_hand_calculated_chain_rule_for_every_layer():
    # One active path. tanh(log(3)/2) = 1/2, so each tanh derivative is 3/4.
    net = NN001.initialize()
    expected = {}
    for name, parameter in vars(net).items():
        parameter.fill(0.0)
        expected[name] = np.zeros_like(parameter)
    a = math.log(3) / 2
    net.w1[0, 0], net.w2[0, 1], net.w3[1, 0] = a / 2, 2 * a, 4
    net.b3[0, 0] = 0.25
    # x=2 yields output 2.25, residual 1 and output derivative 2.
    expected["w3"][1, 0], expected["b3"][0, 0] = 1, 2
    expected["w2"][0, 1], expected["b2"][0, 1] = 3, 6
    expected["w1"][0, 0], expected["b1"][0, 0] = 18 * a, 9 * a
    loss, gradients = net.loss_and_gradients([[2]], [[1.25]])
    assert loss == pytest.approx(1)
    for name, reference in expected.items():
        np.testing.assert_allclose(gradients[name], reference, rtol=1e-14, atol=1e-14)


def reference_case(seed):
    net = NN001.initialize(seed)
    if seed == 7:
        return net, [[2.0]], [[1.25]]
    if seed == 19:
        x = np.array([-1.25, -0.4, 0, 0.2, 1.5])[:, None]
        return net, x, x**2 - 0.4
    if seed == 101:
        path = Path(__file__).resolve().parents[1] / "examples" / "pendulum.csv"
        train = prepare_training(*load_pairs(path, "length_m", "period_s")).train
        return net, train.x, train.y
    rng = np.random.default_rng(100 + seed)
    for bias in (net.b1, net.b2, net.b3):
        bias[:] = rng.uniform(-0.5, 0.5, bias.shape)
    x = np.linspace(-2, 3, 9)[:, None] if seed == 42 else np.array([[-10.0], [-3], [0.5], [5]])
    return net, x, np.sin(x)


@pytest.mark.parametrize("seed", [7, 19, 42, 73, 101])
def test_all_321_central_differences(seed):
    net, x, y = reference_case(seed)
    before = {name: param.copy() for name, param in vars(net).items()}
    checks = check_gradients(net, x, y)
    assert set(checks) == {"w1", "b1", "w2", "b2", "w3", "b3"}
    assert sum(c.numerical.size for c in checks.values()) == 321
    for name, result in checks.items():
        np.testing.assert_array_equal(getattr(net, name), before[name])
        assert result.analytical.shape == result.numerical.shape == before[name].shape
        assert result.analytical.dtype == result.numerical.dtype == np.float64
        assert result.discrepancy < 1e-5, (seed, name, result.discrepancy)
        np.testing.assert_allclose(
            result.analytical, result.numerical, rtol=1e-5, atol=1e-9, err_msg=name
        )


def test_checker_detects_an_incorrect_gradient(monkeypatch):
    original = NN001.loss_and_gradients

    def wrong_sign(self, x, y):
        loss, gradients = original(self, x, y)
        gradients["w2"] *= -1
        return loss, gradients

    monkeypatch.setattr(NN001, "loss_and_gradients", wrong_sign)
    checks = check_gradients(*reference_case(19))
    assert checks["w2"].discrepancy == pytest.approx(1)
    assert checks["w3"].discrepancy < 1e-5


def test_batch_is_average_of_single_observation_gradients():
    net, x, y = reference_case(42)
    batch_loss, batch = net.loss_and_gradients(x, y)
    individual = [net.loss_and_gradients(x[i:i+1], y[i:i+1]) for i in range(len(x))]
    assert batch_loss == pytest.approx(np.mean([loss for loss, _ in individual]))
    assert batch_loss == mean_squared_error(net.forward(x).output, y)
    for name, gradient in batch.items():
        expected = np.mean([g[name] for _, g in individual], axis=0)
        np.testing.assert_allclose(gradient, expected, atol=1e-14, rtol=1e-14)


def test_perfect_predictions_have_zero_loss_and_gradients():
    net, x, _ = reference_case(42)
    loss, gradients = net.loss_and_gradients(x, net.forward(x).output)
    assert loss == 0
    for gradient in gradients.values():
        np.testing.assert_array_equal(gradient, 0)
        assert GradientCheck(gradient, gradient).discrepancy == 0


def test_saturated_hidden_layers_have_zero_derivative():
    net = NN001.initialize()
    net.b1.fill(100)
    net.b2.fill(-100)
    with np.errstate(all="raise"):
        loss, grads = net.loss_and_gradients([[1e-250], [1e-200]], [[5], [6]])
    assert loss > 0
    for name in ("w1", "b1", "w2", "b2"):
        np.testing.assert_array_equal(grads[name], 0)
    assert np.all(grads["w3"] != 0)


@pytest.mark.parametrize(
    "bad", [1, [1, 2], [[1]], [[1, 2]], [[[1]], [[2]]], np.empty((0, 1)),
            [[np.nan], [1]], [[-np.inf], [0]], [[np.inf], [0]]]
)
def test_malformed_batches_never_broadcast(bad):
    good = [[1.0], [2.0]]
    for function in (mean_squared_error, NN001.initialize().loss_and_gradients):
        with pytest.raises(ValueError):
            function(good, bad)
        with pytest.raises(ValueError):
            function(bad, good)


@pytest.mark.parametrize("value", [True, 1j, "1", None])
def test_non_real_targets(value):
    with pytest.raises(TypeError):
        NN001.initialize().loss_and_gradients([[1]], [[value]])


def test_large_and_tiny_residuals():
    with np.errstate(all="raise"):
        assert mean_squared_error([[2e154], [0], [0], [0]], [[0]] * 4) == pytest.approx(1e308)
        assert mean_squared_error([[1e-160]], [[0]]) == 1e-320
        for residual in (1e-200, 1e200):
            with pytest.raises(ValueError, match="MSE"):
                mean_squared_error([[residual]], [[0]])
        with pytest.raises(ValueError, match="residuals"):
            mean_squared_error([[1e308]], [[-1e308]])


def test_nonfinite_parameters_and_overflowing_gradients_are_rejected():
    net = NN001.initialize()
    net.w3[0, 0] = np.nan
    with pytest.raises(ValueError, match="w3"):
        net.loss_and_gradients([[0]], [[1]])
    # Zero hidden activations make the output finite, but d2 overflows.
    net.w3[0, 0] = 1e308
    with pytest.raises(ValueError, match="backpropagation|gradient"):
        net.loss_and_gradients([[0]], [[2]])


@pytest.mark.parametrize("step", [0, -1, np.inf, np.nan, 1e-300])
def test_invalid_or_unrepresentable_step(step):
    with pytest.raises(ValueError, match="step"):
        check_gradients(*reference_case(7), step=step)
