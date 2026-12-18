# Conflict handling

Question: **What is the fine for an overdue library book?**

## 1. Agents flag the conflict (escalated)

- Conflicting sources (Overdue Fines / Library Fines and Limits): LIB-2024 says Rs 2; CIR-2025-14 says Rs 5

```json
[
  {
    "unit": "Rs",
    "subject": "Overdue Fines / Library Fines and Limits",
    "sources": [
      {
        "doc_id": "LIB-2024",
        "title": "Central Library Rules 2024",
        "type": "policy",
        "date": "2024-06-25",
        "page": 3,
        "section": "3.1",
        "sentence": "A fine of Rs 2 per day is charged for each overdue book.",
        "values": [
          "2"
        ]
      },
      {
        "doc_id": "CIR-2025-14",
        "title": "Circular 2025/14 - Academic Council Decisions",
        "type": "circular",
        "date": "2025-10-03",
        "page": 1,
        "section": "2",
        "sentence": "With effect from 1 November 2025, the fine for each overdue book is revised to Rs 5 per day.",
        "values": [
          "5"
        ]
      }
    ],
    "proposed_governing": "CIR-2025-14",
    "basis": "Latest-dated source (CIR-2025-14, 2025-10-03) normally overrides earlier ones, but all of them are on record until staff confirm."
  }
]
```

## 2. Draft sent to staff (contains a ⚠ block)

```
Here is what the college documents say about your question:
• A fine of Rs 2 per day is charged for each overdue book. [1]
• With effect from 1 November 2025, the fine for each overdue book is revised to Rs 5 per day. [2]

⚠ Our documents conflict on this point: Central Library Rules 2024 (LIB-2024, dated 2024-06-25) states Rs 2; Circular 2025/14 - Academic Council Decisions (CIR-2025-14, dated 2025-10-03) states Rs 5. Staff must confirm which applies before this is sent.

Sources:
[1] Central Library Rules 2024 (LIB-2024), Section 3.1 Overdue Fines, p.3
[2] Circular 2025/14 - Academic Council Decisions (CIR-2025-14), Section 2 Library Fines and Limits, p.1
```

## 3. Approval attempted WITHOUT a ruling is refused

HTTP 422: `Unresolved warning (⚠) remains in the reply. Choose the governing source for each conflict or edit the text to supply the answer.`

## 4. Staff rule on the conflict and approve

```
Here is what the college documents say about your question:
• A fine of Rs 2 per day is charged for each overdue book. [1]
• With effect from 1 November 2025, the fine for each overdue book is revised to Rs 5 per day. [2]

✔ Confirmed by Dr. Rao: per Circular 2025/14 - Academic Council Decisions (CIR-2025-14, dated 2025-10-03), the figure is Rs 5.

Sources:
[1] Central Library Rules 2024 (LIB-2024), Section 3.1 Overdue Fines, p.3
[2] Circular 2025/14 - Academic Council Decisions (CIR-2025-14), Section 2 Library Fines and Limits, p.1
```

Staff note: Circular 2025/14 is the later Academic Council decision; applies from 1 Nov 2025.
