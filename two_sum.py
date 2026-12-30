def two_sum(nums, target):
    """Return the indices of the two numbers in ``nums`` that sum to ``target``.

    Uses a hash map from value to index for O(n) time complexity.

    Args:
        nums: A sequence of integers.
        target: The target sum.

    Returns:
        A tuple ``(i, j)`` with ``i < j`` and ``nums[i] + nums[j] == target``.

    Raises:
        ValueError: If no two numbers sum to ``target``.
    """
    seen = {}
    for i, num in enumerate(nums):
        complement = target - num
        if complement in seen:
            return (seen[complement], i)
        seen[num] = i
    raise ValueError(f"No two numbers in {nums!r} sum to {target}")


if __name__ == "__main__":
    assert two_sum([2, 7, 11, 15], 9) == (0, 1)
    assert two_sum([3, 2, 4], 6) == (1, 2)
    assert two_sum([3, 3], 6) == (0, 1)
    assert two_sum([0, 4, 3, 0], 0) == (0, 3)

    try:
        two_sum([1, 2, 3], 100)
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for no solution")

    print("All tests passed.")
