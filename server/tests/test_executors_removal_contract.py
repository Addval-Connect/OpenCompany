"""Contrato del retiro de executors y sidecar Node.js (PR #86).

Fija rojo-primero los dos bloqueantes de la revisión de JotaConts
(2026-12-09):

1. Semillas de onboarding: los JSON que el paquete shippea
   (``.opencompany/workflows/*.json`` + ``import.json``) no deben declarar
   tipos de nodo retirados — ``validate_workflow`` sobre los grafos reales
   debe pasar sin ``UNKNOWN_NODE_TYPE``. Antes del fix: el validator
   rechazaba la semilla, ``example_loader`` la saltaba con un warning y
   ``routers/database.py`` marcaba ``examples_loaded=True`` igual — cada
   instalación nueva perdía 2 de 3 ejemplos para siempre y el onboarding
   «Open AI Assistant» terminaba en «example was not found».

2. Éxito fantasma: un ``node_type`` sin handler (p. ej. ``pythonExecutor``
   persistido en un grafo viejo) debe FALLAR, no devolver ``success: True``
   desde el fallback de ``_dispatch``. Antes del fix: ``handle_execute_node``
   no valida el tipo y ``force=true`` salta el gate de ``execute_workflow`` —
   el nodo reportaba éxito sin ejecutar nada y los nodos posteriores seguían
   con datos falsos.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# Los grafos de ejemplo que el paquete shippea (deploy/ec2 los copia al host).
SEED_FILES = [
    REPO_ROOT / ".opencompany" / "workflows" / "AI_Assistant.json",
    REPO_ROOT / ".opencompany" / "workflows" / "AI_Employee.json",
    REPO_ROOT / "import.json",
]

RETIRED_TYPES = {
    "pythonExecutor",
    "javascriptExecutor",
    "typescriptExecutor",
    "montyExecutor",
}


class TestSeedWorkflowsValidate:
    """Los grafos de ejemplo reales del paquete validan contra el registro."""

    @pytest.mark.asyncio
    async def test_shipped_seeds_validate_without_unknown_node_type(self):
        import nodes  # noqa: F401  (poblar el registro de plugins)
        from services.workflow_validator import validate_workflow

        for seed in SEED_FILES:
            graph = json.loads(seed.read_text(encoding="utf-8"))
            parameters = graph.get("nodeParameters")
            report = await validate_workflow(
                graph.get("nodes", []),
                graph.get("edges", []),
                parameters_by_id=parameters if isinstance(parameters, dict) else None,
            )
            unknown = [
                e for e in report.get("errors", []) if e.get("code") == "UNKNOWN_NODE_TYPE"
            ]
            assert not unknown, (
                f"{seed.name}: la semilla declara tipos sin plugin registrado "
                f"(el example_loader la saltaría y examples_loaded=True impide "
                f"reintentar): {unknown}"
            )

    def test_shipped_seeds_do_not_mention_retired_types_in_nodes(self):
        for seed in SEED_FILES:
            graph = json.loads(seed.read_text(encoding="utf-8"))
            present = {n.get("type") for n in graph.get("nodes", [])} & RETIRED_TYPES
            assert not present, f"{seed.name}: nodos de tipos retirados: {sorted(present)}"


class TestNoPhantomSuccess:
    """Un node_type sin handler falla cerrado; el fallback ya no sonríe."""

    async def test_removed_node_type_fails_closed(self, harness):
        result = await harness.executor.execute(
            node_id="1:pythonExecutor:1",
            node_type="pythonExecutor",
            parameters={"code": "output = 2 + 2"},
            context=harness.build_context(),
        )
        assert result.get("success") is False, (
            "un tipo retirado sin handler devolvió éxito sin ejecutar nada "
            f"(éxito fantasma de la revisión): {result}"
        )
        assert "UNKNOWN_NODE_TYPE" in str(result.get("error", "")).upper()

    async def test_fallback_generic_success_message_is_gone(self, harness):
        result = await harness.executor.execute(
            node_id="node-x",
            node_type="tipoInexistenteDePrueba",
            parameters={},
            context=harness.build_context(),
        )
        assert result.get("success") is False
        # El mensaje genérico «Node {id} executed» ya no debe producirse
        # para tipos sin handler.
        assert "executed" not in str(result.get("result", ""))
