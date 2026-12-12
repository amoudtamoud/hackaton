package com.learnova.hub.compliance;

import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/compliance")
public class ComplianceController {

  private final ComplianceService svc;
  private final ScopeService scope;
  private final ComplianceQueryService query;

  public ComplianceController(ComplianceService svc, ScopeService scope,
                              ComplianceQueryService query) {
    this.svc = svc; this.scope = scope; this.query = query;
  }

  @GetMapping("/mine")
  public ComplianceService.EmployeeCompliance mine() {
    Session s = scope.currentSession();
    scope.requirePersonScope(s.email());
    return svc.evaluateAll().stream()
        .filter(ec -> ec.email().equalsIgnoreCase(s.email()))
        .findFirst().orElse(new ComplianceService.EmployeeCompliance(
            0, s.email(), "Unknown", ComplianceStatus.NotApplicable, List.of(), false, null, null));
  }

  @GetMapping("/company")
  public Map<String,Object> company() {
    scope.requireRole(com.learnova.hub.security.Role.Training, com.learnova.hub.security.Role.Finance);
    var evals = svc.evaluateAll();
    return Map.of(
        "obligationRate", svc.obligationRate(evals),
        "employeeRate",   svc.employeeRate(evals),
        "evaluatedCount", evals.size()
    );
  }

  /**
   * The manager's active direct reports only, with the same scoped figures as the AI agent API
   * (ComplianceQueryService), so the dashboard and the assistant always agree.
   */
  @GetMapping("/team")
  public Map<String,Object> team() {
    scope.requireRole(com.learnova.hub.security.Role.Manager);
    var evals = query.evaluate(scope.peopleIn("DIRECT_REPORTS"));
    return Map.of("items", evals, "summary", query.summarize(evals));
  }
}
