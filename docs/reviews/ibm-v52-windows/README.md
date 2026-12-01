# Independent Windows review evidence for v5.2

Read REVIEW.md first. These are archived observations, not tests newly passed by later engine fixes.

Run the portable reproducer from the repository root using an environment with requirements installed:

```powershell
.\.venv\Scripts\python.exe docs/reviews/ibm-v52-windows/reproduce_bounds.py
```

It imports the current repository engine and creates results in a new temporary folder by default. An optional output-directory argument is supported. It prints comparisons, including `contains: false` for known baseline defects, and actual subset entity counts. It is an investigative reproducer, not yet an assertion-based regression test. Add permanent regression tests when implementing fixes.

The original reproduction reduces BUFFER_CAP to 1024 bytes for the oversized-child branch. Expected geometry came from ezdxf's full geometry read. Fresh single/batched comparison JSONs exclude batch-internal copies. Review setup used overlays disabled; it did not verify the native GUI or full 1.75 GB export.
