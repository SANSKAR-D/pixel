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


def three_sum(nums: list[int]) -> list[list[int]]:
    """Return all unique triplets that sum to 0.

    Sorts the input and uses two pointers for O(n^2) time complexity.

    Args:
        nums: A list of integers.

    Returns:
        A list of unique triplets ``[a, b, c]`` with ``a + b + c == 0``.
    """
    nums = sorted(nums)
    result = []
    n = len(nums)
    for i in range(n - 2):
        if i > 0 and nums[i] == nums[i - 1]:
            continue
        left, right = i + 1, n - 1
        while left < right:
            total = nums[i] + nums[left] + nums[right]
            if total < 0:
                left += 1
            elif total > 0:
                right -= 1
            else:
                result.append([nums[i], nums[left], nums[right]])
                left += 1
                right -= 1
                while left < right and nums[left] == nums[left - 1]:
                    left += 1
                while left < right and nums[right] == nums[right + 1]:
                    right -= 1
    return result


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

    assert three_sum([-1, 0, 1, 2, -1, -4]) == [[-1, -1, 2], [-1, 0, 1]]
    assert three_sum([0, 1, 1]) == []
    assert three_sum([0, 0, 0]) == [[0, 0, 0]]
    assert three_sum([0, 0, 0, 0]) == [[0, 0, 0]]
    assert three_sum([-2, 0, 1, 1, 2]) == [[-2, 0, 2], [-2, 1, 1]]
    assert three_sum([]) == []
    assert three_sum([1, 2]) == []

    print("All tests passed.")
