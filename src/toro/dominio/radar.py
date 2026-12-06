"""Conversões de radar (física, independente de fornecedor)."""


def dbz_para_mm_h(dbz: float) -> float:
    """Marshall–Palmer: Z = 200·R^1.6."""
    z: float = 10 ** (dbz / 10)
    return round(float((z / 200) ** (1 / 1.6)), 1)
