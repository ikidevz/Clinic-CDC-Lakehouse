from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class Scale:
    branches: int
    providers: int
    patients: int
    appointments: int  # initial, covers 30 days of history and the next 7 days
    daily_new_patients: int
    daily_new_appointments: int
    # target; the real number follows the appointments scheduled that day
    daily_status_updates: int
    daily_cancellations: int
    daily_encounters: int  # target; ditto
    daily_prescriptions: int
    daily_lab_orders: int
    daily_lab_results: int
    daily_contact_updates: int
    daily_late_updates: int


PROFILES: dict[str, Scale] = {
    "tiny": Scale(2, 6, 200, 600, 4, 15, 22, 3, 11, 9, 6, 5, 3, 3),
    "dev": Scale(4, 25, 2_000, 6_000, 12, 150, 220, 12, 110, 90, 60, 50, 6, 4),
    "demo": Scale(12, 150, 20_000, 60_000, 120, 1_500, 2_200, 120, 1_100, 900, 600, 500, 60, 40),
    "stress": Scale(40, 600, 200_000, 600_000, 1_200, 15_000, 22_000, 1_200, 11_000, 9_000, 6_000, 5_000, 600, 400),
}

BRANCH_WEIGHTS = [18, 14, 12, 10, 9, 8, 7, 6, 5, 4, 4, 3]
HOUR_WEIGHTS = {
    8: 0.07,
    9: 0.11,
    10: 0.12,
    11: 0.11,
    12: 0.05,
    13: 0.09,
    14: 0.12,
    15: 0.12,
    16: 0.10,
    17: 0.07,
    18: 0.04,
}
AGE_BANDS = [((0, 17), 0.18), ((18, 39), 0.34),
             ((40, 64), 0.32), ((65, 95), 0.16)]
RX_PER_ENCOUNTER = ([0, 1, 2, 3], [0.20, 0.50, 0.22, 0.08])
LAB_PER_ENCOUNTER = ([0, 1, 2], [0.55, 0.35, 0.10])
COMPLETE_RATE = 0.88
