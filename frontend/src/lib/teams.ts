import type { Demand, StaffMember } from "../types";

/**
 * Who can take a project of a demand type: the people on its team (its demand managers and its SPOCs) and the
 * manager. This mirrors the server rule (the server enforces it; this only keeps the pickers honest). A demand
 * manager's staff list already holds just their own team, so they only ever see their own people here.
 */
export function eligibleStaff(
  staff: StaffMember[],
  demands: Demand[],
  demandId: number | null | undefined,
): StaffMember[] {
  const demand = demands.find((d) => d.id === demandId);
  if (!demand || demand.managers.length === 0) return [];
  return staff.filter((s) => s.active && (s.role === "manager" || s.demand_id === demand.id));
}

/** A demand manager's demand list holds just their own demand type: every assignment of theirs uses it. */
export function ownDemandOf(demands: Demand[], canPickAnyDemand: boolean): Demand | null {
  return !canPickAnyDemand && demands.length === 1 ? demands[0]! : null;
}

/** Demand types that can take work right now: active and with at least one demand manager. */
export const usableDemands = (demands: Demand[]) => demands.filter((d) => d.active && d.managers.length > 0);
