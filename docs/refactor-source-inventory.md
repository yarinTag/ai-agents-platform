# Refactor source inventory

Source text read on 2026-10-30 after merging master 523913e. Project modules were not imported or executed; this is source-size evidence, not test/build/runtime verification.

Owned source/config files inventoried: 473. Largest file: 482 physical lines. Files above 500: 0.

Dependency folders, caches, generated build outputs and generated package-lock.json are excluded. Markdown documentation is outside the code limit. The unrelated existing :memory:.ses artifact was not edited.

| Area | Files | Maximum physical lines |
|---|---:|---:|
| . | 4 | 112 |
| poc | 25 | 473 |
| backend | 9 | 326 |
| backend/api | 55 | 378 |
| backend/approvals | 3 | 450 |
| backend/chat | 2 | 447 |
| backend/config | 1 | 349 |
| backend/db | 3 | 214 |
| backend/events | 2 | 309 |
| backend/memory | 2 | 112 |
| backend/messages | 2 | 265 |
| backend/queue | 7 | 270 |
| backend/scheduler | 5 | 223 |
| backend/security | 7 | 247 |
| backend/teams | 2 | 165 |
| backend/war_room | 2 | 163 |
| backend/workflow_assistant | 8 | 446 |
| config | 2 | 30 |
| dashboard | 6 | 28 |
| dashboard/src | 186 | 470 |
| dashboard/tests | 1 | 37 |
| events | 4 | 109 |
| integrations | 2 | 61 |
| orchestration | 16 | 482 |
| plugins | 5 | 195 |
| runtime | 18 | 298 |
| storage | 41 | 378 |
| tests | 40 | 435 |
| workflows | 13 | 336 |

## Largest source files

| File | Physical lines |
|---|---:|
| orchestration/supervisor_resolver.py | 482 |
| runtime_adapter.py | 473 |
| dashboard/src/components/workflows/useWorkflowBuilder.ts | 470 |
| dashboard/src/pages/useMcpConnectorActions.tsx | 456 |
| dashboard/src/components/workflows/WorkflowCanvasGraph.tsx | 454 |
| backend/approvals/router.py | 450 |
| backend/chat/router.py | 447 |
| dashboard/src/components/office/OfficeCanvas.tsx | 447 |
| backend/workflow_assistant/service.py | 446 |
| dashboard/src/components/workflows/WorkflowStepsPanel.tsx | 435 |
| tests/test_workflow_assistant.py | 435 |
| dashboard/src/components/chat/AgentChatContent.tsx | 430 |
| dashboard/src/pages/OrganizationPage.tsx | 428 |
| orchestration/code_indexer.py | 428 |
| dashboard/src/components/memory/ProjectSharedMemoryModal.tsx | 408 |
| dashboard/src/components/layout/AppSidebar.tsx | 404 |
| tests/test_org_auth_and_department_users.py | 404 |
| dashboard/src/components/office/OfficeRightSidebar.tsx | 403 |
| dashboard/src/components/common/FolderPickerModal.tsx | 398 |
| dashboard/src/pages/useSkillsPage.tsx | 397 |
| tests/test_department_mcp_governance.py | 396 |
| verify_full_e2e_flow.py | 396 |
| dashboard/src/pages/useTasksPage.tsx | 392 |
| dashboard/src/pages/Tasks.tsx | 390 |
| dashboard/src/index.css | 385 |
| dashboard/src/components/office/AgentDeskDrawer.tsx | 382 |
| backend/workflow_assistant/generation.py | 380 |
| dashboard/src/components/warroom/WarRoomModal.tsx | 380 |
| backend/api/workflows_generation.py | 378 |
| dashboard/src/pages/Workflows.tsx | 378 |

## Interpretation

All reported owned source files are below the limit. Source parsing/conflict-marker review does not establish successful compilation, preserved runtime behavior or failure isolation. See refactor-implementation.md for source-review evidence and remaining limits.
