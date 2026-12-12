import { createContext, useContext } from "react";

import type { Me } from "./api";

const RANK: Record<Me["role"], number> = { viewer: 0, operator: 1, approver: 2 };

export const SessionContext = createContext<Me | undefined>(undefined);

/** Whether the signed-in caller holds ``role`` or a higher one. */
export function useCan(role: Me["role"]): boolean {
  const me = useContext(SessionContext);
  return me !== undefined && RANK[me.role] >= RANK[role];
}

export function useMe(): Me | undefined {
  return useContext(SessionContext);
}
