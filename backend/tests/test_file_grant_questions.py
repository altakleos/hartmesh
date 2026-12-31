from deerflow.access import files
from deerflow.spaces.contract import Permission


def test_audience_mutation_and_residency():
    for bits in range(32):
        p = Permission(bits)
        assert files.in_audience(p) == bool(p & Permission.READ or p & Permission.EXPORT)
        assert files.can_mutate(p) == bool(p & Permission.WRITE or p & Permission.OPERATE)
        assert files.resident_ready(p) == bool(p & Permission.READ and p & Permission.WRITE)
