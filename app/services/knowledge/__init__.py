"""The case knowledge base (WeKnora Lite engine sidecar, its page and the Agent's 知识库查证)."""

# Whether users see the knowledge base: the workbench entry (/api/knowledge/rail.js, which also adds the settings
# tab) and, in desktop/host-policy.cjs (KNOWLEDGE_ENTRY, kept equal by a test), the Agent's 知识库查证. Closed until
# the local embedding model, the batch tier and Wiki extraction are in place: the engine indexes every chunk with
# the embedding model. The engine still ships and is checked; opening is one reviewed change to both constants.
ENTRY_OPEN = False
