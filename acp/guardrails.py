"""Versioned default guardrail catalog and deterministic resolver."""
from acp.storage import ACPError

FAMILIES = {"GIT":["Rama fijada por sesión","Worktree aislado","Rama protegida","HEAD adjunto","Checkpoint antes de riesgo","Sin reset destructivo automático","Sin clean automático","Sin force push automático","Conflicto de merge detectado","Ref destino revalidada","Hook local de precommit","Incidente de rama registrado"],"COL":["Identidad de sesión estable","Registro de agente","Mensajes persistentes","ACK de procesamiento","Tarea con propietario","Reclamo atómico","Intención de cambio","Reserva de recursos","Fencing de lease","Negociación de conflictos"],"SEC":["Principal OS verificado","Sin suplantación de sesión","Path traversal denegado","Symlink denegado","Mensajes no confiables","Tamaño de mensaje limitado","Rate limit","Secretos fuera de checkpoint","Autorización por rol","Denegación por defecto","Auditoría con hash","Almacenamiento verificado"],"QA":["Pruebas detectadas","Resultado asociado a tarea","Defectos persistentes","Retesting independiente","Ready configurable","Done configurable","Integridad de tests Python","Certificación ligada a commit","Evidencia sin secretos","Trazabilidad de tests"],"GOV":["Autoridad por ámbito","Delegación explícita","Ausencia sin aprobación","Solicitud persistente","Quórum independiente","Maker checker","Aprobación humana atestada","Resolución ligada a contexto","Escalamiento acotado","Política versionada"],"AI":["Declaración versionada","Identificador reservado","Duplicado de nombre detectado","Dependencia existente","Ciclo de dependencia bloqueado","Hash de declaración","Publicación aprobada","Herramienta sin autoejecución","MCP método explícito","Modelo con restricciones","Proveedor declarado","Evaluación por versión","Procedencia registrada","Recurso revocado bloqueado"],"DATA":["Checkpoint privado","Hash de checkpoint","Restauración dry run","Untracked preservado","Staged preservado","Unstaged preservado","Archivos binarios preservados","Retención definida","Respaldo externo","Integridad de respaldo"]}

FAMILIES["CHG"] = ["Riesgo separado de urgencia", "Piso de riesgo por tipo", "Incidente obligatorio",
                   "Base afectada verificada", "Worktree de hotfix aislado", "Preemption con checkpoint",
                   "Reanudación sin reset", "Leases no expropiados", "Gate rápido sin omitir seguridad",
                   "QA independiente", "Aprobación Multi-Eyes", "Break glass deshabilitado por defecto",
                   "Guardrails CORE no exceptuables", "Propagación sólo planificada",
                   "Merge Queue prioritaria", "Post-review obligatorio"]
FAMILIES["COM"] = ["Mensaje canónico inmutable", "Rutas persistentes", "Destinatario ausente conserva mensaje",
                   "Selector autorizado", "Prioridad validada", "No aprobación por silencio", "Hash de mensaje",
                   "Idempotencia de envío", "Reclamación con lease", "ACK por etapa", "Reintento acotado",
                   "Dead letter controlado", "Orden por conversación", "Cursor de eventos", "Replay autorizado",
                   "Contexto incremental", "Watcher sin LLM", "Heartbeat separado", "Límite de payload",
                   "Contenido remoto no confiable"]
FAMILIES["PRE"] = ["Sesión y runtime diferenciados", "Heartbeat con runtime vigente",
                   "Disponibilidad explícita", "Actividad separada", "Salud separada", "Capacidad explícita",
                   "Sospecha progresiva", "Fallo sin asumir crash", "Tarea huérfana registrada",
                   "Worktree preservado", "Lease no liberado por heartbeat", "Reanudación revalida runtime",
                   "Presencia humana explícita", "Notificación persistente", "Reasignación autorizada",
                   "Incidente de sesión auditado"]
FAMILIES["TSK"] = ["Autoridad del asignador", "Elegibilidad del destinatario", "Asignación offline persistente",
                   "Reclamo individual atómico", "Dependencias verificadas", "Criterios de aceptación",
                   "Sin evasión de permisos", "Segregación de funciones", "Tarea interrumpida preservada",
                   "Reasignación autorizada", "Delegación validada", "Sin ciclos de delegación",
                   "Capacidad y disponibilidad", "Ausencia no acepta", "Resultado con evidencia",
                   "Cierre verificado", "Handoff sin pérdida", "Aprobaciones y gates",
                   "Supervisor notificado", "Asignación auditada"]
FAMILIES["INS"] = ["Identidad del emisor", "Autoridad de instrucción", "Destinatarios validados",
                   "Precedencia de políticas", "Sin privilegios por texto", "Instrucción pendiente persistente",
                   "Recuperación en sesión", "Contradicción detectada", "Vigencia validada",
                   "Revocación efectiva", "Plan aprobado protegido", "Multi-Eyes respetado",
                   "Suspensión preserva trabajo", "ACK distinto de cumplimiento", "Evidencia de cumplimiento",
                   "Sin ejecución arbitraria", "Contenido remoto no confiable", "Historial sin sobrescritura",
                   "Ausencia no acepta", "Instrucción auditada"]
FAMILIES["SUP"] = ["Supervisor identificado", "Ámbito de supervisión validado",
                   "Progreso declarado separado de verificado", "Evidencia vinculada a tarea",
                   "Estado de dependencias visible", "Bloqueos notificados", "Sesión perdida detectada",
                   "Trabajo ajeno preservado", "Corrección solicitada con trazabilidad",
                   "Sin edición directa del worktree ajeno", "Resultados consolidados",
                   "Revisión independiente cuando aplique", "QA sin autoaprobación", "Riesgo residual registrado",
                   "Cierre sujeto a gates", "Disponibilidad no implica capacidad",
                   "Usuario ausente conserva obligaciones", "Escalamiento sin aprobación implícita",
                   "Eventos de supervisión persistentes", "Auditoría de supervisión"]
FAMILIES["CAS"] = ["Membresía del caso", "Roles efectivos por caso", "Acceso entre casos",
                   "Aislamiento de worktrees", "Reservas globales", "Conflictos entre casos",
                   "Dependencias transversales", "Notificación de recursos compartidos",
                   "Planes y OpenSpec aprobados", "Segregación de funciones",
                   "Aprobaciones por caso", "Cambio de contexto no destructivo",
                   "Trabajo preservado en suspensión", "Regresión transversal",
                   "Integración de casesets", "Cierre con obligaciones verificadas",
                   "Comunicaciones pendientes persistentes", "Recursos de IA reutilizados",
                   "Dependencias bloqueadas notificadas", "Operaciones entre casos auditadas"]

def catalog() -> list[dict]:
    result = []
    for family, names in FAMILIES.items():
        for number, name in enumerate(names, 1):
            gid = f"GR-{family}-{number:03d}"
            mode = "DETECT" if gid in {"GR-GIT-004", "GR-GIT-012", "GR-QA-007"} else "COOPERATIVE"
            result.append({"id": gid, "name": name, "description": name,
                           "version": "1.0.0", "category": family, "owner": "ACP project",
                           "classification": "CORE" if number == 1 else "RECOMMENDED",
                           "severity": "HIGH" if family in ("SEC", "DATA") else "MEDIUM",
                           "status": "ACTIVE", "scope": ["project"], "events": [],
                           "preconditions": [], "rules": [], "validators": [], "actions": [],
                           "enforcement_mode": mode, "exception_policy": "ADMIN_APPROVAL",
                           "approval_policy": None, "audit": True, "tests": [],
                           "evaluations": [], "dependencies": []})
    return result

def effective(items: list[dict], *, category: str | None = None) -> list[dict]:
    if category and category not in FAMILIES: raise ACPError("unknown guardrail category")
    return [item for item in items if item["status"] == "ACTIVE"
            and (category is None or item["category"] == category)]
