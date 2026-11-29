import { useQuery } from "@tanstack/react-query";

import api from "@/lib/api/client";
import type { UnitHistoryResponse } from "@/lib/types/api";

/** The student's unit-by-unit record for the Progress History page. */
export function useUnitHistory() {
  return useQuery({
    queryKey: ["student-unit-history"],
    queryFn: async () => {
      const res = await api.get<UnitHistoryResponse>("/student/progress/units");
      return res.data;
    },
  });
}
