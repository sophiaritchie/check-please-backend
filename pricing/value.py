"""Feed-value metrics shown in the email ($/kg protein, cents/MJ energy)."""
from __future__ import annotations


def dollars_per_kg_protein(delivered_per_tonne: float, cp_pct: float) -> float:
    """$/t -> $/kg of crude protein. CP% of 9.6 means 96 kg CP per tonne."""
    kg_cp_per_tonne = cp_pct / 100.0 * 1000.0
    if kg_cp_per_tonne <= 0:
        raise ValueError("cp_pct must be > 0")
    return delivered_per_tonne / kg_cp_per_tonne


def cents_per_mj_energy(delivered_per_tonne: float, me_mj_per_kg: float) -> float:
    """$/t -> cents per MJ of metabolisable energy. ME 10.49 MJ/kg = 10490 MJ/t."""
    mj_per_tonne = me_mj_per_kg * 1000.0
    if mj_per_tonne <= 0:
        raise ValueError("me_mj_per_kg must be > 0")
    return delivered_per_tonne * 100.0 / mj_per_tonne
