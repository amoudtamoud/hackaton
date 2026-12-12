package com.learnova.hub.integrity;

import com.learnova.hub.integrity.IntegrityRules.Thresholds;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Suspicious activity review, for the Training role only. Every call checks the role; managers,
 * employees and Finance get 403.
 */
@RestController
@RequestMapping("/api/integrity")
public class IntegrityController {
  private final ScopeService scope;
  private final IntegrityService integrity;
  private final IntegrityTriageService triage;

  public IntegrityController(ScopeService scope, IntegrityService integrity, IntegrityTriageService triage) {
    this.scope = scope; this.integrity = integrity; this.triage = triage;
  }

  private Session training() {
    scope.requireRole(Role.Training);
    return scope.currentSession();
  }

  /** The review queue, its thresholds and the latest scan with its data coverage. */
  @GetMapping("/overview")
  public Map<String, Object> overview() {
    training();
    List<IntegrityService.CaseSummary> cases = integrity.cases();
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("thresholds", integrity.thresholds());
    out.put("lastScan", integrity.lastScan());
    out.put("cases", cases);
    return out;
  }

  /** The menu counter. */
  @GetMapping("/pending")
  public Map<String, Integer> pending() {
    Session s = training();
    return Map.of("count", integrity.pendingFor(s.email()));
  }

  @PostMapping("/scan")
  public IntegrityService.ScanResult scan() {
    Session s = training();
    return integrity.scan(s.email(), s.role().name());
  }

  @GetMapping("/cases/{employeeId}")
  public Map<String, Object> caseOf(@PathVariable String employeeId) {
    Session s = training();
    return withSelf(integrity.caseOf(employeeId), s);
  }

  /** The case, and whether it is the reviewer's own (which they may read but not decide). */
  private Map<String, Object> withSelf(IntegrityService.CaseDetail c, Session s) {
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("person", c.person());
    out.put("status", c.status());
    out.put("flags", c.flags());
    out.put("triage", c.triage());
    out.put("ownCase", integrity.isSelf(c.person(), s.email()));
    return out;
  }

  @PostMapping("/cases/{employeeId}/triage")
  public Map<String, Object> triage(@PathVariable String employeeId,
      @RequestHeader(value = "Authorization", required = false) String authorization) {
    Session s = training();
    return withSelf(triage.triage(employeeId, authorization, s.email(), s.role().name()), s);
  }

  @PostMapping("/cases/{employeeId}/decision")
  public Map<String, Object> decide(@PathVariable String employeeId,
                                    @RequestBody IntegrityService.Decision decision) {
    Session s = training();
    return withSelf(integrity.decide(employeeId, decision, s.email(), s.role().name()), s);
  }

  @PutMapping("/thresholds")
  public Thresholds thresholds(@RequestBody Thresholds thresholds) {
    Session s = training();
    return integrity.updateThresholds(thresholds, s.email());
  }
}
