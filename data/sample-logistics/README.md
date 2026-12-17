# Corpus de ejemplo

Estos tres documentos son ficticios, públicos y preparados para probar citas y
comparaciones entre documentos. La fuente editable vive junto al generador; los
PDF se pueden regenerar con `python data/sample-logistics/generate_pdfs.py`.

El generador produce las tres guías `*-v2.pdf` de cinco páginas. En producción
están indexadas como v2. Para publicar cambios futuros usa claves nuevas. El perfil
`scripts/local.ps1` selecciona `DOCUMENT_SAMPLE_VERSION=v2`. Ejecuta
`uv run python -m ops_agent.ingestion seed-sample` con ese perfil en la
base desechable antes de probarlas. Las claves originales siguen siendo las
predeterminadas fuera de ese perfil para conservar las citas de la demo publicada.
