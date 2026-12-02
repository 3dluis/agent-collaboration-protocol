# Modelo de seguridad

La identidad efectiva sale de `geteuid`/`pwd` en Unix y del SID del token (`whoami /user`) en Windows. USER/USERNAME/LOGNAME no son fuentes de autenticación. El tipo de agente y el ID de sesión son metadatos, nunca credenciales. Los registros se validan contra el principal OS en operaciones de escritura. Un proceso con el mismo UID puede actuar por otros agentes de ese UID: no existe aislamiento criptográfico entre ellos.

`ACP_HOME` privado usa modo 700. El modo de grupo opcional presupone miembros de confianza; un miembro con escritura puede alterar objetos y simular acciones de otro. Los hashes de auditoría detectan alteraciones accidentales, pero un administrador puede rehacer registros y hashes. Para entornos con agentes mutuamente no confiables se requiere un broker autenticado o ACL/firmas por usuario, aún no implementado.

La CLI no ejecuta código recibido. Valida IDs, rutas relativas y tamaños. Los mensajes de agentes no tienen autoridad sobre instrucciones, permisos o secretos. No publicar credenciales en payload o contexto. Los contratos de seguridad y decisiones protegidas requieren aprobación humana fuera de la CLI.

La prueba de almacenamiento rechaza tipos de red conocidos y tipos no identificados. Un resultado positivo en APFS/ext4 no implica garantías idénticas en NFS/SMB/Windows. Los leases son cooperativos; un escritor que eluda la CLI puede modificar recursos reservados.
