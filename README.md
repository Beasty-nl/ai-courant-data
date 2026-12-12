# ai-courant-data
Auto create AI-Courant

## Inhoud

- `data/JJJJ-MM-DD.json` – de dagelijkse editie (gezet door de dagtaak). De site haalt die op met `ophalen.php`.
- `benchmarks/` – cijfers voor de pagina AI-Benchmark (Artificial Analysis, Arena, Epoch AI), elke maandag ververst door de GitHub Action **Benchmarks verversen** (`.github/workflows/benchmarks.yml`, script `scripts/benchmarks_ophalen.py`). `benchmarks/lijst.json` noemt elk bestand met zijn sha256; de site haalt met `benchmarks-ophalen.php` alleen op wat anders is.
- De API-sleutel van Artificial Analysis staat als repository secret `AA_API_KEY`, nooit in een bestand.
