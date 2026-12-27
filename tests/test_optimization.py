"""Stage 4 checks for simultaneous, transactional gradient descent."""

import math

import pytest

np = pytest.importorskip("numpy")

from ai_rd.neural import NN001, mean_squared_error
from ai_rd.optimization import gradient_step, mini_batch_pass
from ai_rd.training import prepare_training


@pytest.fixture
def quadratic():
    x = np.linspace(-1, 1, 1_000)
    return prepare_training(x, x**2, seed=42).train


def snapshot(network):
    return {name: param.copy() for name, param in vars(network).items()}


def assert_parameters(network, expected):
    for name, value in expected.items():
        np.testing.assert_array_equal(getattr(network, name), value)


@pytest.mark.parametrize("rate", [1e-4, 0.001, 0.01, 0.05, 0.1])
def test_step_uses_every_stage_three_derivative_once(quadratic, rate):
    net = NN001.initialize(42)
    before = snapshot(net)
    x, y = quadratic.x, quadratic.y
    loss, grads = net.loss_and_gradients(x, y)
    result = gradient_step(net, x, y, learning_rate=rate)
    assert result.steps == 1
    assert result.loss_before == loss
    assert result.loss_after == mean_squared_error(result.network.forward(x).output, y)
    assert result.loss_after < loss
    assert_parameters(net, before)
    for name, old in before.items():
        updated = getattr(result.network, name)
        assert updated.dtype == np.float64
        assert not np.shares_memory(updated, getattr(net, name))
        np.testing.assert_array_equal(updated, old - rate * grads[name])
        assert np.all(updated != old)


def test_hand_calculated_shuffle_and_short_last_batch():
    # A zero network can change only b3. Seed 42 gives indices 4, 2, 3, 1, 0.
    # Batch means 4, 3, 1 give b3 = 0 → 1 → 1.5 → 1.375 at rate 1/8.
    net = NN001.initialize()
    for parameter in vars(net).values():
        parameter.fill(0)
    x = np.arange(5)[:, None]
    result = mini_batch_pass(net, x, x + 1, batch_size=2, seed=42, learning_rate=0.125)
    assert result.steps == 3
    assert result.network.b3.item() == pytest.approx(1.375)
    for name, param in vars(result.network).items():
        if name != "b3":
            np.testing.assert_array_equal(param, 0)


@pytest.mark.parametrize("size", [1, 4, 13, 32])
def test_pass_matches_seeded_sequence_of_paired_steps(size):
    x = np.linspace(-1, 1, 13)[:, None]
    y = np.sin(x)
    original_x, original_y = x.copy(), y.copy()
    net = NN001.initialize(19)
    expected = net
    order = np.random.default_rng(7).permutation(len(x))
    for start in range(0, len(x), size):
        rows = order[start:start + size]
        expected = gradient_step(expected, x[rows], y[rows]).network
    result = mini_batch_pass(net, x, y, seed=7, batch_size=size)
    assert result.steps == math.ceil(len(x) / size)
    assert_parameters(result.network, vars(expected))
    assert result.loss_before == mean_squared_error(net.forward(x).output, y)
    assert result.loss_after == mean_squared_error(expected.forward(x).output, y)
    np.testing.assert_array_equal(x, original_x)
    np.testing.assert_array_equal(y, original_y)


def test_seed_replays_pass_exactly_and_controls_order(quadratic):
    def run(seed):
        return mini_batch_pass(NN001.initialize(19), quadratic.x, quadratic.y, seed=seed)

    a, b, c = run(7), run(7), run(73)
    assert a.steps == b.steps == 22
    assert a.loss_after == b.loss_after
    assert_parameters(a.network, vars(b.network))
    assert not np.array_equal(a.network.w2, c.network.w2)


def test_fixed_quadratic_optimization_budget(quadratic):
    # Fixed number of passes on training rows only. No validation or stopping rule.
    net = NN001.initialize(42)
    before = mean_squared_error(net.forward(quadratic.x).output, quadratic.y)
    for seed in range(42, 142):
        result = mini_batch_pass(net, quadratic.x, quadratic.y, seed=seed)
        net = result.network
    assert result.loss_after < 0.1 * before


def test_stationary_point_is_a_valid_no_op():
    net = NN001.initialize()
    x = np.array([[1.0], [2.0]])
    result = gradient_step(net, x, net.forward(x).output)
    assert result.loss_before == result.loss_after == 0
    assert_parameters(result.network, vars(net))


@pytest.mark.parametrize("rate", [1.0, 10.0, 1e6, 1e308])
def test_excessive_steps_leave_source_intact(quadratic, rate):
    net = NN001.initialize()
    before = snapshot(net)
    with pytest.raises(ValueError, match="increased|finite|range"):
        gradient_step(net, quadratic.x, quadratic.y, learning_rate=rate)
    assert_parameters(net, before)


def test_arithmetic_overflow_and_lost_updates():
    net = NN001.initialize()
    before = snapshot(net)
    with pytest.raises(ValueError, match="update exceeds"):
        gradient_step(net, [[0]], [[10]], learning_rate=1e308)
    with pytest.raises(ValueError, match="rounding"):
        gradient_step(net, [[0]], [[0.1]], learning_rate=5e-324)
    assert_parameters(net, before)


def test_failed_second_batch_does_not_commit_first_batch():
    net = NN001.initialize()
    before = snapshot(net)
    with pytest.raises(ValueError, match="batch 2: batch loss increased"):
        mini_batch_pass(net, [[3], [0]], [[1], [1]], seed=42, batch_size=1, learning_rate=0.1)
    assert_parameters(net, before)


@pytest.mark.parametrize("fault", ["loss", "nan", "inf", "shape", "missing", "extra"])
def test_invalid_derivatives_or_loss_cannot_cause_partial_update(monkeypatch, fault):
    net = NN001.initialize()
    before = snapshot(net)
    loss, gradients = net.loss_and_gradients([[0.5]], [[1.0]])
    if fault == "loss":
        loss = math.nan
    elif fault == "shape":
        gradients["b3"] = np.zeros(1)
    elif fault == "missing":
        del gradients["b3"]
    elif fault == "extra":
        gradients["other"] = np.ones((1, 1))
    else:
        gradients["b3"][0, 0] = float(fault)
    monkeypatch.setattr(NN001, "loss_and_gradients", lambda self, x, y: (loss, gradients))
    with pytest.raises(ValueError, match="gradient|loss"):
        gradient_step(net, [[0.5]], [[1.0]])
    assert_parameters(net, before)


def test_invalid_parameters_targets_and_candidate_loss():
    net = NN001.initialize()
    with pytest.raises(ValueError, match="MSE"):
        gradient_step(net, [[0]], [[1]], learning_rate=1e200)
    with pytest.raises(ValueError, match="target"):
        mini_batch_pass(net, [[0], [1]], [[0], [np.inf]], batch_size=1)
    with pytest.raises(ValueError, match="shapes"):
        mini_batch_pass(net, [[0], [1]], [[0]], batch_size=1)
    net.b3.fill(np.nan)
    with pytest.raises(ValueError, match="b3"):
        gradient_step(net, [[0]], [[1]])


@pytest.mark.parametrize("rate", [0, -0.1, True, np.nan, np.inf, "0.1", None])
def test_invalid_learning_rates(rate):
    with pytest.raises(ValueError, match="learning_rate"):
        gradient_step(NN001.initialize(), [[0]], [[1]], learning_rate=rate)


@pytest.mark.parametrize("size", [0, -1, 1.5, True])
def test_invalid_batch_sizes(size):
    with pytest.raises(ValueError, match="batch_size"):
        mini_batch_pass(NN001.initialize(), [[0]], [[1]], batch_size=size)


@pytest.mark.parametrize("seed", [-1, 0.1, None, True])
def test_invalid_shuffle_seeds(seed):
    with pytest.raises(ValueError, match="seed"):
        mini_batch_pass(NN001.initialize(), [[0]], [[1]], seed=seed)
