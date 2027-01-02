from tortoise.utils import chunk


def test_chunk_without_batch_size_yields_whole_iterable() -> None:
    items = [1, 2, 3]
    assert list(chunk(items)) == [items]
    assert list(chunk(items, 0)) == [items]


def test_chunk_splits_with_short_last_batch() -> None:
    assert list(chunk(range(5), 2)) == [(0, 1), (2, 3), (4,)]


def test_chunk_exact_multiple() -> None:
    assert list(chunk([1, 2, 3, 4], 2)) == [(1, 2), (3, 4)]


def test_chunk_batch_larger_than_input() -> None:
    assert list(chunk([1, 2], 10)) == [(1, 2)]


def test_chunk_empty_input_with_batch_size_yields_nothing() -> None:
    assert list(chunk([], 3)) == []


def test_chunk_accepts_generators() -> None:
    assert list(chunk((i for i in range(3)), 2)) == [(0, 1), (2,)]
