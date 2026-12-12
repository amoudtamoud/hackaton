package com.learnova.hub.kpi;

import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import org.springframework.web.bind.annotation.*;

import java.time.LocalDate;
import java.util.Map;

@RestController
@RequestMapping("/api/kpis")
public class KpiController {

  private final KpiService svc;
  private final ScopeService scope;

  public KpiController(KpiService svc, ScopeService scope) { this.svc = svc; this.scope = scope; }

  @GetMapping
  public Map<String,Object> get(
      @RequestParam(required = false) String bu,
      @RequestParam(required = false) Boolean internal,
      @RequestParam(required = false) String from,
      @RequestParam(required = false) String to) {
    scope.requireRole(Role.Training, Role.Finance, Role.Manager);
    var filter = new KpiService.KpiFilter(bu, internal,
        from == null ? null : LocalDate.parse(from),
        to   == null ? null : LocalDate.parse(to));
    // A manager sees their active direct reports only; the AI agent API uses the same scope.
    if (scope.currentSession().role() == Role.Manager) {
      return svc.compute(filter, scope.peopleIn("DIRECT_REPORTS"), false);
    }
    return svc.compute(filter);
  }
}
