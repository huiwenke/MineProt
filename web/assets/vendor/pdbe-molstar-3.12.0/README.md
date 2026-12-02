# PDBe Molstar 3.12.0

Vendored browser assets for search, PAE and Salign result pages.
No npm install or local build is needed.

Source: https://registry.npmjs.org/pdbe-molstar/-/pdbe-molstar-3.12.0.tgz

Package SHA-512 (base64):
`OuNEZp/6gESgrTVE2d6wRojwZBLVQbtUCzFtxhUkBYQAc4kGvbnHGKwMTEMITyLt2XSuqk9zNEp/QU+3yOMC+A==`

The package integrity was verified against npm's published integrity value.
The included LICENSE and `pdbe-molstar-plugin.js.LICENSE.txt` apply to the
plugin and its bundled dependencies.

The unmodified light stylesheet is also included as `pdbe-molstar-light.css`.
Source: https://cdn.jsdelivr.net/npm/pdbe-molstar@3.12.0/build/pdbe-molstar-light.css

## Local quality-tooltip correction

The JavaScript bundle's Model Archive quality label provider divides its sum
by the number of annotated residues. Ligands without residue-level metrics
previously produced `0 / 0` and displayed `pLDDT: NaN`.

For pLDDT only, when no selected residue has a metric, the local patch averages
the selected atoms' finite B-factors within 0–100 and labels the fallback source.
Other metrics without values are omitted. Existing residue metrics are unchanged.
The patch uses the bundle's own `OrderedSet.forEach`, so both interval and array
selections are handled. Its fallback calculation is:

```javascript
let sum = 0, count = 0;
for (const { indices, unit } of loci.elements) {
    const b = unit.model.atomicConformation?.B_iso_or_equiv;
    if (!b?.isDefined) continue;
    OrderedSet.forEach(indices, index => {
        const value = b.value(unit.elements[index]);
        if (Number.isFinite(value) && value >= 0 && value <= 100) {
            sum += value;
            count++;
        }
    });
}
// If count is zero, omit the metric instead of dividing by zero.
// Otherwise use sum / count and identify the source as B-factor.
```
