"""The case knowledge base (WeKnora Lite engine sidecar, its page and the Agent's 知识库查证)."""

# Whether users see the knowledge base: the workbench entry (/api/knowledge/rail.js, which also adds the settings
# tab) and, in desktop/host-policy.cjs (KNOWLEDGE_ENTRY, kept equal by a test), the Agent's 知识库查证. Open in 0.2.1:
# the local embedding model (the fourth weight), the batch tier and Wiki extraction are in place. Closing it again is
# one reviewed change to both constants; closed, nothing of the knowledge base runs.
ENTRY_OPEN = True
