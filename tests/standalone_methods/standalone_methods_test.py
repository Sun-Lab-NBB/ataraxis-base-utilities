"""Contains tests for functions provided by the standalone_methods.py module."""

from typing import Any
from unittest.mock import patch

import numpy as np
import pytest

from ataraxis_base_utilities import (
    ensure_list,
    error_format,
    chunk_iterable,
    guard_agent_call,
    resolve_worker_count,
    convert_array_to_bytes,
    convert_bytes_to_array,
    convert_bytes_to_scalar,
    convert_scalar_to_bytes,
    resolve_parallel_job_capacity,
)


@pytest.mark.parametrize(
    "input_item, expected",
    [
        ([1, 2, 3], [1, 2, 3]),
        ((1, 2, 3), [1, 2, 3]),
        ({1, 2, 3}, [1, 2, 3]),
        ([1], [1]),
        ((1), [1]),
        ({1}, [1]),
        (np.array([1, 2, 3]), [1, 2, 3]),
        (np.array([[1, 2, 3], [4, 5, 6]]), [[1, 2, 3], [4, 5, 6]]),
        (np.array([1]), [1]),
        # Single-element arrays keep every dimension above the first, so only a flat one collapses to a bare scalar.
        (np.array([[7]]), [[7]]),
        (np.array([[[9]]]), [[[9]]]),
        (np.array([[1, 2]]), [[1, 2]]),
        # A zero-dimensional array is a scalar to some numpy methods and an array to others, so it is pinned here.
        (np.array(5), [5]),
        # Empty arrays convert to an empty list at every dimensionality.
        (np.array([]), []),
        (np.empty((0, 3)), []),
        (1, [1]),
        (1.0, [1.0]),
        ("a", ["a"]),
        (True, [True]),
        (None, [None]),
        (np.int32(1), [1]),
    ],
)
def test_ensure_list(input_item: Any, expected: list[Any]) -> None:
    """Verifies the functioning of the ensure_list() function for all supported input scenarios."""
    output = ensure_list(input_item=input_item)
    # Checks output value.
    assert output == expected
    # Checks output type.
    assert type(output) is type(expected)


def test_ensure_list_error() -> None:
    """Verifies that ensure_list() correctly handles unsupported input types."""
    message = (
        f"Unable to convert the input item to a Python list, as items of type {type(object()).__name__} are not "
        f"supported."
    )
    with pytest.raises(TypeError, match=error_format(message=message)):
        ensure_list(input_item=object())


@pytest.mark.parametrize(
    "input_iterable, chunk_size, expected_chunks",
    [
        ([1, 2, 3, 4, 5], 2, [(1, 2), (3, 4), (5,)]),
        (np.array([1, 2, 3, 4, 5]), 2, [np.array([1, 2]), np.array([3, 4]), np.array([5])]),
        ((1, 2, 3, 4, 5), 3, [(1, 2, 3), (4, 5)]),
        # A narrow dtype pins the documented data type preservation, which a value-only comparison cannot see.
        (
            np.array([1, 2, 3], dtype=np.uint8),
            2,
            [np.array([1, 2], dtype=np.uint8), np.array([3], dtype=np.uint8)],
        ),
        # A two-dimensional input pins the documented dimensionality preservation.
        (
            np.arange(6, dtype=np.int16).reshape(3, 2),
            2,
            [np.array([[0, 1], [2, 3]], dtype=np.int16), np.array([[4, 5]], dtype=np.int16)],
        ),
    ],
)
def test_chunk_iterable(input_iterable: Any, chunk_size: int, expected_chunks: Any) -> None:
    """Verifies the functioning of the chunk_iterable() function for various input types and chunk sizes."""
    # Returns a generator that can be iterated to get successive chunks.
    result = list(chunk_iterable(iterable=input_iterable, chunk_size=chunk_size))

    # Verifies that the obtained number of chunks matches expectation.
    assert len(result) == len(expected_chunks)

    # Verifies that the individual chunks match expected chunks.
    for result_chunk, expected_chunk in zip(result, expected_chunks):
        if isinstance(result_chunk, np.ndarray):
            assert np.array_equal(result_chunk, expected_chunk)
            assert result_chunk.dtype == expected_chunk.dtype
            assert result_chunk.ndim == expected_chunk.ndim
        else:
            assert result_chunk == expected_chunk


def test_chunk_iterable_error() -> None:
    """Verifies that chunk_iterable() correctly handles unsupported iterable types and chunk_size values."""
    message: str = (
        f"Unsupported 'iterable' type encountered when chunking iterable. Expected a list, tuple or numpy array, "
        f"but encountered {1} of type {type(1).__name__}."
    )
    with pytest.raises(TypeError, match=error_format(message=message)):
        list(chunk_iterable(iterable=1, chunk_size=2))

    message = (
        f"Unsupported 'chunk_size' value encountered when chunking iterable. Expected a positive non-zero value, "
        f"but encountered {-4}."
    )
    with pytest.raises(ValueError, match=error_format(message=message)):
        list(chunk_iterable(iterable=[1, 2, 3], chunk_size=-4))


def test_chunk_iterable_validates_at_call_time() -> None:
    """Verifies that chunk_iterable() raises on invalid arguments before the returned generator is advanced."""
    with pytest.raises(TypeError, match="Unsupported 'iterable' type"):
        chunk_iterable(iterable=1, chunk_size=2)

    with pytest.raises(ValueError, match="Unsupported 'chunk_size' value"):
        chunk_iterable(iterable=[1, 2, 3], chunk_size=0)


@pytest.mark.parametrize(
    "requested, reserved, mock_cpu, expected",
    [
        # Explicit request within the physical core count is honored exactly, reserved cores do not apply: 8 on 16.
        (8, 2, 16, 8),
        # Explicit request over the physical core count is clamped to every core, not to available minus reserved.
        (50, 2, 16, 16),
        # Explicit request for every core is honored in full, the reserved cores are not held back.
        (16, 2, 16, 16),
        # Zero auto-resolves to all cores minus the reserved cores: 16 - 2 = 14.
        (0, 2, 16, 14),
        # Negative auto-resolves the same as zero: 16 - 2 = 14.
        (-1, 2, 16, 14),
        # Auto-resolution clamps to 1 when the available cores equal the reserved cores.
        (0, 4, 4, 1),
        # Auto-resolution with zero reserved cores returns the full core count.
        (0, 0, 8, 8),
        # cpu_count returns None, so the budget falls back to 1.
        (0, 2, None, 1),
        # Explicit request of 1 on a large machine returns 1.
        (1, 2, 16, 1),
    ],
)
def test_resolve_worker_count(requested: int, reserved: int, mock_cpu: int | None, expected: int) -> None:
    """Verifies resolve_worker_count() honors explicit requests, reserves only on auto-resolution, and floors at 1."""
    with patch("ataraxis_base_utilities.standalone_methods.standalone_methods.cpu_count", return_value=mock_cpu):
        result = resolve_worker_count(requested_workers=requested, reserved_cores=reserved)
    assert result == expected


def test_resolve_worker_count_error() -> None:
    """Verifies resolve_worker_count() raises errors for negative reserved_cores."""
    with pytest.raises(ValueError, match="Invalid 'reserved_cores' value"):
        resolve_worker_count(reserved_cores=-1)


@pytest.mark.parametrize(
    "workers_per_job, mock_cpu, expected",
    [
        (4, 16, 4),
        (8, 16, 2),
        (1, 8, 8),
        (16, 16, 1),
        (32, 16, 1),
        # cpu_count returns None: always 1.
        (4, None, 1),
    ],
)
def test_resolve_parallel_job_capacity(workers_per_job: int, mock_cpu: int | None, expected: int) -> None:
    """Verifies resolve_parallel_job_capacity() for various core counts and None fallback."""
    with patch("ataraxis_base_utilities.standalone_methods.standalone_methods.cpu_count", return_value=mock_cpu):
        result = resolve_parallel_job_capacity(workers_per_job=workers_per_job)
    assert result == expected


@pytest.mark.parametrize("workers_per_job", [0, -1, -10])
def test_resolve_parallel_job_capacity_error(workers_per_job: int) -> None:
    """Verifies resolve_parallel_job_capacity() raises errors for invalid workers_per_job."""
    with pytest.raises(ValueError, match="Invalid 'workers_per_job' value"):
        resolve_parallel_job_capacity(workers_per_job=workers_per_job)


@pytest.mark.parametrize(
    "value, dtype, expected_nbytes",
    [
        (42, np.dtype("<i8"), 8),
        (0, np.dtype("<i8"), 8),
        (-1, np.dtype("<i4"), 4),
        (255, np.dtype("uint8"), 1),
        (1000, np.dtype("<u4"), 4),
        (3.14, np.dtype("<f8"), 8),
        (-2.5, np.dtype("<f4"), 4),
        (1, np.dtype(">i2"), 2),
        (True, np.dtype("bool"), 1),
        (0, np.dtype("uint8"), 1),
        (np.int32(42), np.dtype("<i4"), 4),
        (np.float64(3.14), np.dtype("<f8"), 8),
    ],
)
def test_convert_scalar_to_bytes(value: Any, dtype: np.dtype[Any], expected_nbytes: int) -> None:
    """Verifies convert_scalar_to_bytes() produces correct shape, dtype, and byte count for various dtypes."""
    result = convert_scalar_to_bytes(value=value, dtype=dtype)
    assert result.dtype == np.uint8
    assert result.ndim == 1
    assert result.nbytes == expected_nbytes

    # Roundtrip verification: deserialize and compare.
    roundtrip = convert_bytes_to_scalar(data=result, dtype=dtype)
    expected_val = dtype.type(value).item()
    assert roundtrip == pytest.approx(expected_val)


def test_convert_scalar_to_bytes_cache() -> None:
    """Verifies that the LRU cache returns correct values and different inputs produce different results."""
    dtype = np.dtype("<i4")

    # Same value+dtype should return equivalent arrays.
    first_result = convert_scalar_to_bytes(value=42, dtype=dtype)
    second_result = convert_scalar_to_bytes(value=42, dtype=dtype)
    assert np.array_equal(first_result, second_result)

    # Different values should produce different byte arrays.
    different_value_result = convert_scalar_to_bytes(value=43, dtype=dtype)
    assert not np.array_equal(first_result, different_value_result)

    # Mutating one result should not affect subsequent calls (copy safety).
    first_result[0] = 0
    post_mutation_result = convert_scalar_to_bytes(value=42, dtype=dtype)
    assert np.array_equal(second_result, post_mutation_result)


def test_convert_scalar_to_bytes_signed_zero() -> None:
    """Verifies that values comparing equal to zero each serialize to their own byte pattern."""
    # Negative zero is serialized first, which is the order that lets a shared cache entry poison the rest.
    negative_zero = convert_scalar_to_bytes(value=-0.0, dtype=np.dtype("<f8"))
    positive_zero = convert_scalar_to_bytes(value=0.0, dtype=np.dtype("<f8"))
    integer_zero = convert_scalar_to_bytes(value=0, dtype=np.dtype("<f8"))
    boolean_zero = convert_scalar_to_bytes(value=False, dtype=np.dtype("<f8"))

    # Only negative zero carries the sign bit in the most significant byte.
    assert negative_zero.tolist() == [0, 0, 0, 0, 0, 0, 0, 128]
    assert positive_zero.tolist() == [0, 0, 0, 0, 0, 0, 0, 0]
    assert integer_zero.tolist() == [0, 0, 0, 0, 0, 0, 0, 0]
    assert boolean_zero.tolist() == [0, 0, 0, 0, 0, 0, 0, 0]

    # The sign survives the round trip, which np.signbit resolves where an equality comparison cannot.
    assert np.signbit(convert_bytes_to_scalar(data=negative_zero, dtype=np.dtype("<f8")))
    assert not np.signbit(convert_bytes_to_scalar(data=positive_zero, dtype=np.dtype("<f8")))

    # The same separation holds at float32 width.
    assert convert_scalar_to_bytes(value=-0.0, dtype=np.dtype("<f4")).tolist() == [0, 0, 0, 128]
    assert convert_scalar_to_bytes(value=0.0, dtype=np.dtype("<f4")).tolist() == [0, 0, 0, 0]


def test_convert_scalar_to_bytes_fractional_float_error() -> None:
    """Verifies that convert_scalar_to_bytes() rejects a fractional float bound for an integer dtype."""
    # The default dtype is a signed 64-bit integer, so an omitted dtype reaches the guard too.
    with pytest.raises(ValueError, match="Invalid 'value' argument"):
        convert_scalar_to_bytes(value=3.14)

    with pytest.raises(ValueError, match="Invalid 'value' argument"):
        convert_scalar_to_bytes(value=-2.5, dtype=np.dtype("<u8"))

    # A numpy float is unwrapped to a Python float before the guard, so it is rejected on the same terms.
    with pytest.raises(ValueError, match="Invalid 'value' argument"):
        convert_scalar_to_bytes(value=np.float64(0.5), dtype=np.dtype("<i4"))

    # An integral float round trips exactly through an integer dtype, so it stays accepted.
    assert convert_bytes_to_scalar(data=convert_scalar_to_bytes(value=5.0)) == 5

    # Booleans are integers in Python, so they stay accepted against an integer dtype.
    boolean_bytes = convert_scalar_to_bytes(value=True, dtype=np.dtype("<u8"))
    assert convert_bytes_to_scalar(data=boolean_bytes, dtype=np.dtype("<u8")) == 1

    # A float dtype represents the fraction, so the same value passes against it.
    fractional_bytes = convert_scalar_to_bytes(value=3.14, dtype=np.dtype("<f8"))
    assert convert_bytes_to_scalar(data=fractional_bytes, dtype=np.dtype("<f8")) == pytest.approx(3.14)


@pytest.mark.parametrize(
    "value, dtype",
    [
        # Every integer width rejects the first value above its maximum and the first value below its minimum.
        (256, np.dtype("uint8")),
        (-1, np.dtype("uint8")),
        (128, np.dtype("int8")),
        (-129, np.dtype("int8")),
        (2**31, np.dtype("<i4")),
        (-(2**31) - 1, np.dtype("<i4")),
        (2**64, np.dtype("<u8")),
        (2**63, np.dtype("<i8")),
        # An integral float clears the fractional guard, so the range guard is what rejects it.
        (300.0, np.dtype("uint8")),
        (-1.0, np.dtype("uint8")),
        # A finite float above the float width rounds to infinity during the cast, which is silent data loss.
        (1e300, np.dtype("<f4")),
        (-1e300, np.dtype("<f4")),
        (65600.0, np.dtype("<f2")),
        # An integer too large to cast to a float reaches the float branch without overflowing the comparison.
        (10**400, np.dtype("<f8")),
    ],
)
def test_convert_scalar_to_bytes_range_error(value: Any, dtype: np.dtype[Any]) -> None:
    """Verifies convert_scalar_to_bytes() rejects values the target dtype is unable to represent."""
    with pytest.raises(ValueError, match="Invalid 'value' argument"):
        convert_scalar_to_bytes(value=value, dtype=dtype)


@pytest.mark.parametrize(
    "value, dtype",
    [
        # The exact bounds of each integer width stay accepted, so the guard rejects nothing that fits.
        (255, np.dtype("uint8")),
        (0, np.dtype("uint8")),
        (127, np.dtype("int8")),
        (-128, np.dtype("int8")),
        (2**63 - 1, np.dtype("<i8")),
        (2**64 - 1, np.dtype("<u8")),
        # The largest finite float of each width casts without rounding to infinity.
        (float(np.finfo(np.float32).max), np.dtype("<f4")),
        (float(-np.finfo(np.float32).max), np.dtype("<f4")),
        # Infinity and NaN are representable at every float width, so the guard lets them through.
        (float("inf"), np.dtype("<f8")),
        (float("-inf"), np.dtype("<f4")),
        (float("nan"), np.dtype("<f8")),
        # A bool dtype coerces every value it is given, so it carries no range to enforce.
        (2, np.dtype("bool")),
        (-1, np.dtype("bool")),
    ],
)
def test_convert_scalar_to_bytes_range_boundaries(value: Any, dtype: np.dtype[Any]) -> None:
    """Verifies convert_scalar_to_bytes() accepts every value the target dtype is able to represent."""
    result = convert_scalar_to_bytes(value=value, dtype=dtype)
    assert result.dtype == np.uint8
    assert result.nbytes == dtype.itemsize


def test_conversion_functions_accept_non_contiguous_arrays() -> None:
    """Verifies that the byte conversion functions compact strided inputs rather than rejecting them."""
    # A step slice produces a 1D array that satisfies every declared precondition while being non-contiguous.
    strided_bytes = np.arange(16, dtype=np.uint8)[::2]
    assert not strided_bytes.flags["C_CONTIGUOUS"]
    expected_scalar = np.frombuffer(strided_bytes.tobytes(), dtype=np.dtype("<i8"))[0].item()
    assert convert_bytes_to_scalar(data=strided_bytes, dtype=np.dtype("<i8")) == expected_scalar

    strided_array = np.arange(10, dtype=np.int64)[::2]
    assert not strided_array.flags["C_CONTIGUOUS"]
    serialized = convert_array_to_bytes(array=strided_array)
    assert serialized.nbytes == strided_array.nbytes
    assert np.array_equal(convert_bytes_to_array(data=serialized, dtype=np.dtype("<i8")), strided_array)


@pytest.mark.parametrize(
    "value, dtype",
    [
        (42, np.dtype("<i8")),
        (-1, np.dtype("<i4")),
        (255, np.dtype("uint8")),
        (1000, np.dtype("<u4")),
        (3.14, np.dtype("<f8")),
        (-2.5, np.dtype("<f4")),
        (1, np.dtype(">i2")),
        (True, np.dtype("bool")),
        (0, np.dtype("<i8")),
        (2**63 - 1, np.dtype("<i8")),
        (2**32 - 1, np.dtype("<u4")),
    ],
)
def test_convert_bytes_to_scalar(value: Any, dtype: np.dtype[Any]) -> None:
    """Verifies roundtrip scalar serialization/deserialization across all supported dtypes."""
    serialized = convert_scalar_to_bytes(value=value, dtype=dtype)
    result = convert_bytes_to_scalar(data=serialized, dtype=dtype)
    expected = dtype.type(value).item()
    assert result == pytest.approx(expected)
    assert isinstance(result, (int, float))


def test_convert_bytes_to_scalar_error() -> None:
    """Verifies convert_bytes_to_scalar() raises errors for invalid inputs."""
    # Wrong size: 4 bytes for an 8-byte dtype.
    wrong_size = np.array([1, 2, 3, 4], dtype=np.uint8)
    with pytest.raises(ValueError, match="Invalid 'data' size"):
        convert_bytes_to_scalar(data=wrong_size, dtype=np.dtype("<i8"))

    # Wrong ndim: 2D array.
    wrong_ndim = np.array([[1, 2], [3, 4]], dtype=np.uint8)
    with pytest.raises(ValueError, match="Invalid 'data' shape"):
        convert_bytes_to_scalar(data=wrong_ndim, dtype=np.dtype("<i4"))

    # Wrong dtype: not uint8.
    wrong_dtype = np.array([1, 2, 3, 4], dtype=np.int32)
    with pytest.raises(TypeError, match="Invalid 'data' type"):
        convert_bytes_to_scalar(data=wrong_dtype, dtype=np.dtype("<i4"))


@pytest.mark.parametrize(
    "array",
    [
        np.array([1, 2, 3, 4], dtype=np.int32),
        np.array([1.5, 2.5, 3.5], dtype=np.float64),
        np.array([True, False, True], dtype=np.bool_),
        np.array([0, 255], dtype=np.uint8),
        np.array([1, 2, 3], dtype=np.int64),
        np.array([1, 2], dtype=np.float32),
    ],
)
def test_convert_array_to_bytes(array: Any) -> None:
    """Verifies convert_array_to_bytes() produces correct uint8 arrays and round-trips correctly."""
    result = convert_array_to_bytes(array=array)
    assert result.dtype == np.uint8
    assert result.ndim == 1
    assert result.nbytes == array.nbytes

    # Roundtrip verification.
    roundtrip = convert_bytes_to_array(data=result, dtype=array.dtype)
    assert np.array_equal(roundtrip, array)


def test_convert_array_to_bytes_error() -> None:
    """Verifies convert_array_to_bytes() raises errors for multidimensional and empty arrays."""
    # Multidimensional array.
    multi_dim = np.array([[1, 2], [3, 4]], dtype=np.int32)
    with pytest.raises(ValueError, match="Invalid 'array' shape"):
        convert_array_to_bytes(array=multi_dim)

    # Empty array.
    empty = np.array([], dtype=np.int32)
    with pytest.raises(ValueError, match="Invalid 'array' size"):
        convert_array_to_bytes(array=empty)

    # Non-array inputs are rejected with the same formatted error the sibling conversion functions raise, rather than
    # reaching the attribute access on the following line.
    for non_array in ([1, 2, 3], (1, 2, 3), 5, "abc", None):
        with pytest.raises(TypeError, match="Invalid 'array' type"):
            convert_array_to_bytes(array=non_array)


@pytest.mark.parametrize(
    "array",
    [
        np.array([10, 20, 30], dtype=np.int32),
        np.array([1.0, 2.0], dtype=np.float64),
        np.array([True, False, True, False], dtype=np.bool_),
        np.array([100, 200], dtype=np.uint16),
    ],
)
def test_convert_bytes_to_array(array: Any) -> None:
    """Verifies roundtrip array serialization/deserialization."""
    serialized = convert_array_to_bytes(array=array)
    result = convert_bytes_to_array(data=serialized, dtype=array.dtype)
    assert np.array_equal(result, array)
    assert result.dtype == array.dtype


def test_convert_bytes_to_array_error() -> None:
    """Verifies convert_bytes_to_array() raises errors for invalid inputs."""
    # Byte count not divisible by dtype itemsize (3 bytes for int32 = 4 bytes).
    bad_size = np.array([1, 2, 3], dtype=np.uint8)
    with pytest.raises(ValueError, match="Invalid 'data' size"):
        convert_bytes_to_array(data=bad_size, dtype=np.dtype("<i4"))

    # Wrong ndim: 2D array.
    wrong_ndim = np.array([[1, 2], [3, 4]], dtype=np.uint8)
    with pytest.raises(ValueError, match="Invalid 'data' shape"):
        convert_bytes_to_array(data=wrong_ndim, dtype=np.dtype("<i4"))

    # Wrong dtype: a non-uint8 array whose byte count still divides evenly, which would otherwise be reinterpreted
    # into silently wrong values instead of being rejected.
    wrong_dtype = np.array([1.0, 2.0, 3.0, 4.0], dtype=np.float64)
    with pytest.raises(TypeError, match="Invalid 'data' type"):
        convert_bytes_to_array(data=wrong_dtype, dtype=np.dtype("<i8"))


@pytest.mark.parametrize(
    "environment, replacement, arguments",
    [
        # Humans run every command.
        ({}, "the set_working_directory_tool tool", ["directory", "/data"]),
        # An MCP server process carries CLAUDECODE, so the CLI subprocesses it launches run.
        ({"CLAUDECODE": "1"}, "the set_working_directory_tool tool", ["directory", "/data"]),
        # An agent runs a command with no MCP replacement.
        ({"CLAUDE_CODE_CHILD_SESSION": "1"}, None, ["directory", "/data"]),
        # An agent reads the help text of every command.
        ({"CLAUDE_CODE_CHILD_SESSION": "1"}, "the set_working_directory_tool tool", ["--help"]),
        ({"CLAUDE_CODE_CHILD_SESSION": "1"}, "the set_working_directory_tool tool", ["directory", "-h"]),
        # An agent runs a replaced command when it sets the override.
        (
            {"CLAUDE_CODE_CHILD_SESSION": "1", "ATARAXIS_AGENT_CLI": "1"},
            "the set_working_directory_tool tool",
            ["directory"],
        ),
    ],
)
def test_guard_agent_call(
    monkeypatch: pytest.MonkeyPatch, environment: dict[str, str], replacement: str | None, arguments: list[str]
) -> None:
    """Verifies guard_agent_call() lets humans, unreplaced commands, help requests, and overridden agent calls run."""
    monkeypatch.delenv("CLAUDE_CODE_CHILD_SESSION", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("ATARAXIS_AGENT_CLI", raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    guard_agent_call(
        server="sollertia-shared-assets",
        command="slsa configure directory",
        replacement=replacement,
        skill="assets:cli-reference",
        arguments=arguments,
    )


@pytest.mark.parametrize(
    "marker, value, override",
    [
        ("CLAUDE_CODE_CHILD_SESSION", "1", None),
        ("CLAUDE_CODE_CHILD_SESSION", "1", "0"),
        ("CLAUDE_CODE_CHILD_SESSION", "1", ""),
    ],
)
def test_guard_agent_call_error(monkeypatch: pytest.MonkeyPatch, marker: str, value: str, override: str | None) -> None:
    """Verifies guard_agent_call() refuses an agent's call to a replaced command unless the override is '1'."""
    monkeypatch.delenv("CLAUDE_CODE_CHILD_SESSION", raising=False)
    monkeypatch.setenv(marker, value)
    monkeypatch.delenv("ATARAXIS_AGENT_CLI", raising=False)
    if override is not None:
        monkeypatch.setenv("ATARAXIS_AGENT_CLI", override)
    message = (
        "Unable to run the 'slsa configure directory' command for an AI agent, as the command is reserved for human "
        "use. Use the set_working_directory_tool tool of the sollertia-shared-assets MCP server instead, or consult "
        "the 'assets:cli-reference' skill."
    )
    with pytest.raises(PermissionError, match=error_format(message)):
        guard_agent_call(
            server="sollertia-shared-assets",
            command="slsa configure directory",
            replacement="the set_working_directory_tool tool",
            skill="assets:cli-reference",
            arguments=["directory", "/data"],
        )
