package dev.tollgate.gateway;

/** Policy levels from DESIGN.md §4; each adds one rule on top of the previous. */
public enum PolicyLevel {
	/** Pass-through: allow everything, measures gateway overhead. */
	L0,
	/** Session tool allowlist + schema validation. */
	L1,
	/** L1 + argument provenance for sensitive tools. */
	L2,
	/** L2 + output marking. */
	L3
}
