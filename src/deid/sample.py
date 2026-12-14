"""A small synthetic clinical warehouse for development and tests: identifiers everywhere they hide.

Patients carry names, MRNs, SSNs, phones, e-mails, street addresses and ZIPs (including ZIP3 areas on
the restricted list, and patients over 89). Notes are written the way clinicians write: the patient's
name, MRN, phone, dates in three formats, a doctor's name, an age over 89.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

import duckdb

FIRST = ["Aisha", "Brandon", "Carmen", "Dmitri", "Elena", "Farid", "Grace", "Hiroshi", "Imani", "Jonas", "Keisha", "Luis", "Marta", "Nikhil"]
LAST = ["Abernathy", "Bellweather", "Castellanos", "Dunleavy", "Eriksson", "Fairbanks", "Galloway", "Hollister", "Ivanova",
        "Jablonski", "Kowalczyk", "Lindqvist", "Montgomery", "Nakamura", "Okonkwo", "Pemberton"]
ZIPS = ["30518", "30043", "30097", "30024", "03601", "05901", "30144", "30062", "30339", "30519"]   # 036/059 are restricted
DX = ["E11.9", "E11.65", "E10.9", "I10", "N18.3", "E78.5"]


def build(con: duckdb.DuckDBPyConnection, n: int = 600, seed: int = 3) -> None:
    rng = random.Random(seed)
    con.execute("""CREATE OR REPLACE TABLE patients (patient_key VARCHAR, mrn VARCHAR, ssn VARCHAR, first_name VARCHAR, last_name VARCHAR,
        birth_date DATE, sex VARCHAR, race VARCHAR, ethnicity VARCHAR, street VARCHAR, city VARCHAR, state VARCHAR, zip VARCHAR,
        phone VARCHAR, email VARCHAR, health_plan_id VARCHAR, death_date DATE)""")
    con.execute("""CREATE OR REPLACE TABLE encounters (encounter_key VARCHAR, patient_key VARCHAR, account_number VARCHAR, admit_date DATE,
        discharge_date DATE, encounter_type VARCHAR, facility_code VARCHAR, attending_npi VARCHAR)""")
    con.execute("CREATE OR REPLACE TABLE diagnoses (patient_key VARCHAR, encounter_key VARCHAR, icd10 VARCHAR, diagnosis_date DATE)")
    con.execute("""CREATE OR REPLACE TABLE labs (patient_key VARCHAR, encounter_key VARCHAR, loinc VARCHAR, value DOUBLE, unit VARCHAR,
        collected_at TIMESTAMP)""")
    con.execute("CREATE OR REPLACE TABLE notes (patient_key VARCHAR, encounter_key VARCHAR, note_type VARCHAR, note_date DATE, text VARCHAR)")
    pts, encs, dxs, labs, notes = [], [], [], [], []
    for i in range(n):
        pk = f"pk{i:06d}"
        first, last = rng.choice(FIRST), rng.choice(LAST)
        age = rng.choice([rng.randint(25, 85)] * 9 + [rng.randint(90, 97)])
        birth = date(2025 - age, rng.randint(1, 12), rng.randint(1, 28))
        mrn, phone = f"M{rng.randint(1000000, 9999999)}", f"678-{rng.randint(200, 999)}-{rng.randint(1000, 9999)}"
        pts.append([pk, mrn, f"{rng.randint(100, 899)}-{rng.randint(10, 99)}-{rng.randint(1000, 9999)}", first, last, birth,
                    rng.choice(["female", "male"]), rng.choice(["white", "black", "asian", "other"]), rng.choice(["hispanic", "not hispanic"]),
                    f"{rng.randint(10, 9999)} Peachtree Ind Blvd", "Buford", "GA", rng.choice(ZIPS), phone,
                    f"{first.lower()}.{last.lower()}{i}@example.com", f"HP{rng.randint(10**8, 10**9)}", None])
        for j in range(rng.randint(1, 3)):
            ek = f"ek{i:06d}{j}"
            admit = date(2020, 1, 1) + timedelta(days=rng.randint(0, 1700))
            encs.append([ek, pk, f"A{rng.randint(10**7, 10**8)}", admit, admit + timedelta(days=rng.randint(0, 6)),
                         rng.choice(["inpatient", "outpatient", "emergency"]), rng.choice(["F01", "F02", "F03"]), f"{rng.randint(10**9, 2 * 10**9)}"])
            icd = rng.choice(DX)
            dxs.append([pk, ek, icd, admit])
            labs.append([pk, ek, "4548-4", round(rng.uniform(5.2, 11.5), 1), "%", admit + timedelta(hours=rng.randint(1, 30))])
            notes.append([pk, ek, "progress", admit,
                          f"{first} {last} (MRN {mrn}) seen on {admit:%m/%d/%Y} by Dr. Whitfield. Pt is a {age} year old with {icd}. "
                          f"Callback {phone}. Last visit {admit - timedelta(days=90):%Y-%m-%d}; follow up {admit + timedelta(days=30):%B %d, %Y}."])
    for table, rows in (("patients", pts), ("encounters", encs), ("diagnoses", dxs), ("labs", labs), ("notes", notes)):
        con.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(rows[0]))})", rows)
