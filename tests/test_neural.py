"""Independent forward-pass and initialization checks for NN-001."""

import math
from dataclasses import replace

import pytest

np = pytest.importorskip("numpy")

from ai_rd.neural import NN001
from ai_rd.training import prepare_training


SHAPES = {
    "w1": (1, 16), "b1": (1, 16),
    "w2": (16, 16), "b2": (1, 16),
    "w3": (16, 1), "b3": (1, 1),
}


@pytest.mark.parametrize("seed", [7, 19, 42, 73, 101])
def test_xavier_draws_shapes_and_repeatability(seed):
    first = NN001.initialize(seed)
    repeat = NN001.initialize(seed)
    other = NN001.initialize(seed + 1)
    rng = np.random.Generator(np.random.PCG64(seed))
    assert sum(p.size for p in vars(first).values()) == 321
    for name, shape in SHAPES.items():
        value = getattr(first, name)
        assert value.shape == shape and value.dtype == np.float64
        np.testing.assert_array_equal(value, getattr(repeat, name))
        assert not np.shares_memory(value, getattr(repeat, name))
        if name.startswith("b"):
            np.testing.assert_array_equal(value, 0)
        else:
            bound = math.sqrt(6 / sum(shape))
            assert np.max(np.abs(value)) <= bound
            expected = (2 * rng.random(shape) - 1) * bound
            np.testing.assert_allclose(value, expected, rtol=0, atol=3e-16)
            assert not np.array_equal(value, getattr(other, name))


def test_hand_calculated_hidden_layers_and_unbounded_output():
    # tanh(log(3)/2) = 1/2. A second neuron contributes a constant 1/2
    # which cancels the second-layer bias. Only neuron 3 reaches the output.
    a = math.log(3) / 2
    net = NN001(**{name: np.zeros(shape) for name, shape in SHAPES.items()})
    net.w1[0, 0] = a
    net.b1[0, 1] = a
    net.w2[0, 3] = 2 * a
    net.w2[1, 3] = 2
    net.b2[0, 3] = -1
    net.w3[3, 0] = 4
    net.b3[0, 0] = 0.25
    result = net.forward([[-1], [0], [1]])
    expected1 = np.zeros((3, 16))
    expected1[:, 0] = [-0.5, 0, 0.5]
    expected1[:, 1] = 0.5
    expected2 = np.zeros((3, 16))
    expected2[:, 3] = [-0.5, 0, 0.5]
    np.testing.assert_allclose(result.hidden1, expected1, rtol=0, atol=1e-15)
    np.testing.assert_allclose(result.hidden2, expected2, rtol=0, atol=1e-15)
    np.testing.assert_allclose(result.output, [[-1.75], [0.25], [2.25]], rtol=0, atol=2e-15)


def test_dense_batch_against_scalar_math_with_nonzero_biases():
    net = NN001.initialize(19)
    net.b1[:] = np.linspace(-1, 1, 16)
    net.b2[:] = np.linspace(0.3, -0.5, 16)
    net.b3[:] = -0.75
    inputs = np.array([[-3.5], [-0.01], [0], [0.2], [4.5]], dtype=np.float32)
    actual = net.forward(inputs)

    def unit(values, weights, biases, j):
        terms = [v * float(weights[i, j]) for i, v in enumerate(values)]
        return math.fsum([float(biases[0, j]), *terms])

    for i, row in enumerate(inputs):
        h1 = [math.tanh(unit([float(row[0])], net.w1, net.b1, j)) for j in range(16)]
        h2 = [math.tanh(unit(h1, net.w2, net.b2, j)) for j in range(16)]
        y = unit(h2, net.w3, net.b3, 0)
        np.testing.assert_allclose(actual.hidden1[i], h1, rtol=0, atol=1e-15)
        np.testing.assert_allclose(actual.hidden2[i], h2, rtol=0, atol=1e-15)
        assert actual.output[i, 0] == pytest.approx(y, abs=2e-15, rel=0)


def test_stage_one_integration_and_no_mutation():
    data = prepare_training(range(100), [i**2 for i in range(100)])
    net = NN001.initialize()
    original = {name: p.copy() for name, p in vars(net).items()}
    for pairs in (data.train, data.validation):
        before = pairs.x.copy()
        result = net.forward(pairs.x)
        assert result.hidden1.shape == result.hidden2.shape == (len(before), 16)
        assert result.output.shape == pairs.y.shape
        assert all(a.dtype == np.float64 for a in vars(result).values())
        np.testing.assert_array_equal(before, pairs.x)
        np.testing.assert_array_equal(result.output, net.forward(before).output)
        one = net.forward(before[:1]).output
        assert one.shape == (1, 1)
        np.testing.assert_allclose(one, result.output[:1], atol=1e-15)
    for name, parameter in vars(net).items():
        np.testing.assert_array_equal(parameter, original[name])


def test_extreme_inputs_saturate_without_nonfinite_results():
    values = np.array([[-1e308], [-1e-310], [0], [1e-310], [1e308]])
    with np.errstate(all="raise"):
        result = NN001.initialize().forward(values)
    for layer in vars(result).values():
        assert np.isfinite(layer).all()
        np.testing.assert_allclose(layer, -layer[::-1], atol=1e-15)
    assert np.max(np.abs(result.hidden1)) == 1
    assert np.max(np.abs(result.hidden2)) <= 1


@pytest.mark.parametrize("name", SHAPES)
def test_each_parameter_rejects_wrong_shape_dtype_and_nonfinite_values(name):
    net = NN001.initialize()
    param = getattr(net, name)
    with pytest.raises(ValueError, match=name):
        replace(net, **{name: param.ravel()})
    with pytest.raises(TypeError, match=name):
        replace(net, **{name: param.astype(np.float32)})
    param.flat[0] = np.nan
    with pytest.raises(ValueError, match=name):
        net.forward([[0.0]])


@pytest.mark.parametrize("bad", [0, [1, 2], [[]], np.empty((0, 1)), [[1, 2]], [[[1]]]])
def test_wrong_input_dimensions(bad):
    with pytest.raises(ValueError, match="shape"):
        NN001.initialize().forward(bad)


@pytest.mark.parametrize("bad", [math.inf, -math.inf, math.nan])
def test_nonfinite_input(bad):
    with pytest.raises(ValueError, match="finite"):
        NN001.initialize().forward([[bad]])


@pytest.mark.parametrize("bad", ["1", 1j, True, None])
def test_non_numeric_or_complex_input(bad):
    with pytest.raises(TypeError, match="real numbers"):
        NN001.initialize().forward([[bad]])


@pytest.mark.parametrize("bad", [-1, 0.25, True, None])
def test_invalid_seed(bad):
    with pytest.raises(ValueError, match="seed"):
        NN001.initialize(bad)


@pytest.mark.parametrize("layer", [1, 2, 3])
def test_overflow_detected_before_activation(layer):
    net = NN001.initialize()
    net.b1[:] = 100
    net.b2[:] = 100
    getattr(net, f"w{layer}")[:] = np.finfo(np.float64).max
    message = "output" if layer == 3 else f"hidden layer {layer}"
    with pytest.raises(ValueError, match=message):
        net.forward([[2.0]])
