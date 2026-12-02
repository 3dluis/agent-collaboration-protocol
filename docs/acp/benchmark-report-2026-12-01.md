# Benchmark local ACP — 1 de diciembre de 2026

## Alcance y entorno

Se ejecutaron dos cargas con 2, 5, 10, 25, 50 y 100 agentes **simulados** en macOS 27.2.1 arm64, Python 3.12.9 y almacenamiento APFS temporal. Cada tamaño se midió una vez, después de registrar las sesiones fuera de la ventana cronometrada. Todos los agentes usan el mismo principal del sistema operativo. No hubo sesiones reales de Codex, Claude Code o Copilot, usuarios OS diferentes, equipos remotos, NFS ni SMB.

`bench/runtime_benchmark.py` lanza un hilo por agente y mide el transporte persistente `ReliableMessages`. Después de cerrar las sesiones, publica deliberadamente un documento canónico sin puntero de ruta y mide una pasada del Project Watcher. `bench/process_benchmark.py` publica desde procesos separados, con un máximo de ocho procesos trabajadores; el inicio de los trabajadores se mide aparte. Las dos cargas tienen distinta concurrencia máxima y sus throughput no son directamente comparables.

| Agentes | Hilos: msg/s | Hilos: p50 publ. ms | Hilos: visib. lote p50 ms | Project Watcher ms | Estado KiB | Lecturas lógicas | Procesos: msg/s | Procesos: p50 publ. ms |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2 | 330.02 | 4.50 | 1.40 | 29.44 | 12.9 | 18 | 336.65 | 5.44 |
| 5 | 584.34 | 7.89 | 2.44 | 26.28 | 28.2 | 42 | 669.09 | 6.85 |
| 10 | 589.43 | 15.71 | 4.04 | 30.05 | 53.9 | 84 | 587.46 | 8.90 |
| 25 | 460.54 | 40.00 | 21.48 | 37.25 | 130.7 | 294 | 809.72 | 8.11 |
| 50 | 374.06 | 108.34 | 27.45 | 47.10 | 258.8 | 772 | 658.57 | 9.83 |
| 100 | 247.74 | 291.68 | 101.50 | 70.53 | 515.0 | 2,406 | 434.17 | 17.36 |

No se perdieron mensajes ni se repitieron IDs en estas corridas. El Project Watcher conservó todos los mensajes con los agentes desconectados, reparó un puntero faltante por tamaño y dejó cero rutas pendientes en la comprobación posterior. A 100 agentes, la ventana de publicación e inspección consumió 0.9194 s de CPU del proceso de hilos; el máximo RSS acumulado fue 35,569,664 bytes. Se observaron 400 publicaciones lógicas en Storage para 100 mensajes, además de 2,406 lecturas. El tamaño total incluye registros de sesiones, auditoría y el mensaje de recuperación inyectado, no solo payloads.

La lectura para idempotencia recorre registros cuando aún no hay marcador. Su costo aumenta con el número de mensajes; los resultados con 100 hilos muestran latencia p50 de 291.68 ms. Es un riesgo de escalamiento que requiere un índice de idempotencia recuperable antes de usar esta implementación para cargas mayores. Las métricas `ru_inblock` y `ru_oublock` devolvieron cero en este APFS y no representan operaciones físicas de disco; por eso el reporte registra operaciones lógicas de Storage y tamaño de archivos. La latencia de visibilidad se calcula tras leer la bandeja al finalizar el lote, de modo que incluye espera dentro del lote y no equivale a una latencia de entrega continua.

Los resultados reproducibles están en [runtime-benchmark-results.json](runtime-benchmark-results.json) y [process-benchmark-results.json](process-benchmark-results.json). El benchmark anterior del mensajero heredado permanece en [benchmark-results.json](benchmark-results.json); mide otra ruta de código. No se han validado durabilidad ante corte eléctrico, límites de CPU del servidor, varios hosts, aislamiento de usuarios, ni latencia real de proveedores.
