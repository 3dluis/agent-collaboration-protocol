# Multi-Eyes y aprobación de artefactos

`acp artifact register` crea un manifiesto canónico de hashes individuales y hash agregado. El catálogo incluye planes, contratos, migraciones, despliegues y OpenSpec. `acp artifact openspec` inspecciona la estructura existente; en este repositorio no hay OpenSpec. `acp artifact update` crea nueva versión e invalida solicitudes anteriores ante cambio material.

El riesgo usa el máximo entre la propuesta, factores y piso por tipo; un agente no puede rebajarlo. LOW exige al menos un aprobador distinto del autor; MEDIUM dos; HIGH tres más un humano; CRITICAL cuatro más dos humanos. TWO_EYES/FOUR_EYES/SIX_EYES/EIGHT_EYES cuentan 1/2/3/4 aprobadores **adicionales**, respectivamente. N_OF_M y ALL_APPROVERS se calculan por principal OS único. Dos sesiones del mismo usuario cuentan una sola vez. Votos HUMAN se rechazan sin atestación externa.

La política de solicitud debe enumerar los principales OS autorizados en `approvers`. Si no existe tal lista, ningún voto se acepta; la ausencia de matriz explícita falla cerrada.

`acp approval request --artifact ID --agent ID --policy JSON --operation OPERACION --scope ALCANCE` registra exactamente la operación y el alcance sometidos a voto. El artefacto debe conservar su hash al solicitar y al votar. `acp execution authorize` emite un token ligado a solicitud, artefacto, hash, sesión, operación y alcance; `acp execution validate` vuelve a comprobar quórum, estado de la solicitud y manifiesto. La aprobación del autor se rechaza. Si faltan votos o cambia el archivo, la operación controlada por el motor falla cerrada. Herramientas externas que no llamen a ACP requieren hook o control servidor adicional.
