"""Read measured plan nodes under both DuckDB JSON layouts."""


def measured_plan(plan):
    if "operator" not in plan:
        return plan

    def normalize(node):
        # 2.0 has intermediate_rows for the actual cardinality. Never
        # substitute estimates or skip the checks on missing metrics.
        node["operator_type"] = node["type"]
        node["operator_cardinality"] = node["intermediate_rows"]
        for child in node.get("children", []):
            normalize(child)

    for root in plan["operator"]:
        normalize(root)
    return {"children": plan["operator"]}
