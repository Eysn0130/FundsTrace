# Competing direction columns · synthetic intake v1

The [earlier physical test](physical_tools.py) is unchanged. It has 16 data rows, two similar columns, opposing ledger orders and a final physical discriminator outside the initial sample. It is a tool test. Its row count cannot establish the stock rule's 20 required steps.

## Independent negative evidence

[Eight new open previews](open_flags.py) use the ordinary API with no installed adapters. They contain two currency books, a printed balance on each side of every movement, a positive amount and competing physical columns 3 and 8. All openings and deltas can be reproduced locally from integers. The CNY opening is beyond exact binary64 integer precision in minor units. The application kept an automatic preview flag in **all eight**. Read the automatic flag, accepted count and persisted direction separately.

| Open input | Physical rows after heading | Stored column | Accepted rows | Independent evidence |
|---|---:|---:|---:|---|
| left | 26 | 3 | 26 | Column 8 conflicts on physical row 27 |
| right | 26 | 8 | 26 | Column 3 conflicts on row 27 |
| tied | 26 | none | 24 | Both readings close |
| both | 26 | none | 24 | Neither reading closes |
| reversed | 26 | none | 24 | The final physical discrepancy is now an opening entry in chronological order |
| short | 20 | none | 18 | Only 18 linked steps |
| first | 26 | 3 | 26 | Column 3 conflicts on rows 2 and 3, column 8 on row 27 |
| days | 26 | 3 | 26 | No second-precision order |

The adverse `first` case changes only the written directions of two opening entries in column 3. Subtraction of each printed opening from its closing amount proves the required side independently of row order. The product counts 24 successful links and one rival. In each separate book the earliest posting has no preceding closing balance. The chain alone never checks that first step against the explicit opening. Two directions in the approved preview therefore contradict the source. This concerns the native preview and persisted column decision. No financial commit was sent for any of these previews. A 24-row preview likewise establishes a shortfall at preview time only.

The initial cold reproducer hit a database file lock because its parent still owned the application connection. After the parent exited the same retained store verified in a fresh process, without replaying any preview. The executable now starts the preview and cold phases as separate subprocesses. Both the original pilot and the reproducibility run were retained.

## Additional boundary

The new opt-in [guard](flag_guard.py) checks an exact eight-column header, literal book identity, CNY or USD, canonical two-place decimals, second-precision chronological order, both polarities and complete physical coverage. It caps sources at the independent readers' single complete page. The independent crate checks each candidate on an explicitly named arithmetic projection with the original cells in original order. This projection confers no heading authority. Both projections must agree with independent integer arithmetic. A unique result must also equal the unmodified native balance rule. The native preview still receives only the unchanged original.

This intentionally withholds both the reverse example and the short one. Full arithmetic cannot waive the application's own admission thresholds. The scope does not infer the meaning of unfamiliar units, channel labels or a missing opening. No raw synthetic identities, original packets, test keys, response logs or local store locators are published.

Use the module prefix `python -B -m research.cloud_2p1.phase2.know_v1.` in the isolated Linux environment with the pinned executable. Run `open_flags` to reproduce the preview and cold observations. Run `flag_checks` to verify the eight public dispositions, physical mutations and the limits of the native and journal readers. These controls are separate from all registered positions and grant no adoption credit.
