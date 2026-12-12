package com.learnova.hub.ai;

import com.learnova.hub.compliance.ComplianceService;
import com.learnova.hub.kpi.KpiService;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.Session;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * §Phase 11 ToolRegistry. Tools are role-gated; the session is taken from the JWT, never the prompt.
 * Each tool returns a single short string (what the fallback engine will paste into templates),
 * which the {@link AnswerVerifier} greps for every number appearing in the LLM text.
 */
@Component
public class ToolRegistry {

  private final ComplianceService compliance;
  private final KpiService kpi;
  private final JdbcTemplate jdbc;

  public ToolRegistry(ComplianceService compliance, KpiService kpi, JdbcTemplate jdbc) {
    this.compliance = compliance; this.kpi = kpi; this.jdbc = jdbc;
  }

  /**
   * Dispatch by very simple keywords (this is the ``intents'' pipeline that also powers fallback).
   * Returns a map of tool-name → short string answer. The map's order is preserved for the UI
   * "Sources used" box.
   */
  public Map<String,String> invokeFor(Session s, String prompt) {
    String p = prompt == null ? "" : prompt.toLowerCase(Locale.ROOT);
    Map<String,String> out = new LinkedHashMap<>();
    if (s.role() == Role.Employee) {
      if (p.contains("deadline")  || p.contains("due") || p.contains("next")) out.put("myNextDeadline", myNextDeadline(s.email()));
      if (p.contains("pending")   || p.contains("mandatory")) out.put("myPendingMandatory", myPendingMandatory(s.email()));
      if (p.contains("recommend") || p.contains("suggest"))    out.put("myRecommendations", myRecommendations(s.email()));
      if (p.contains("complian")  || p.contains("status"))     out.put("myCompliance", myCompliance(s.email()));
    } else if (s.role() == Role.Manager) {
      if (p.contains("risk"))     out.put("reportsAtRisk", reportsAtRisk(s.email()));
      if (p.contains("non") || p.contains("overdue")) out.put("reportsNonCompliant", reportsNonCompliant(s.email()));
      out.put("teamCompliance", teamCompliance(s.email()));
    } else if (s.role() == Role.Training) {
      out.put("companyKpis", companyKpis());
      if (p.contains("bu") || p.contains("compliance")) out.put("buCompliance", buCompliance());
      if (p.contains("ifcam") || p.contains("exception")) out.put("ifcamExceptions", ifcamExceptions());
    } else if (s.role() == Role.Finance) {
      out.put("paidApprovalsPending", paidApprovalsPending());
    }
    if (out.isEmpty()) out.put("none", "unavailable");
    return out;
  }

  private String myNextDeadline(String email) {
    Map<String,Object> row = jdbc.queryForList("""
        SELECT os.course_id, os.target_date
        FROM obligation_state os
        JOIN person p ON p.id = os.person_id
        WHERE p.email_learnova = ?
          AND os.last_status <> 'Compliant'
          AND os.target_date IS NOT NULL
        ORDER BY os.target_date ASC LIMIT 1
        """, email).stream().findFirst().orElse(null);
    return row == null ? "unavailable" : row.get("course_id") + " on " + row.get("target_date");
  }

  private String myPendingMandatory(String email) {
    List<Map<String,Object>> rows = jdbc.queryForList("""
        SELECT a.course_id FROM assignment a
        JOIN person p ON p.id = a.person_id
        WHERE p.email_learnova=? AND a.mandatory=TRUE AND a.status='Active'
        """, email);
    return rows.isEmpty() ? "unavailable"
        : "pending=" + rows.size() + "; courses=" + rows.stream().map(m -> (String) m.get("course_id")).toList();
  }

  private String myRecommendations(String email) {
    List<Map<String,Object>> rows = jdbc.queryForList("""
        SELECT course_id FROM assignment a JOIN person p ON p.id=a.person_id
        WHERE p.email_learnova=? AND a.mandatory=FALSE AND a.status='Active'
        """, email);
    return "recommended=" + rows.size();
  }

  private String myCompliance(String email) {
    var evals = compliance.evaluateAll();
    var mine = evals.stream().filter(e -> e.email().equalsIgnoreCase(email)).findFirst();
    return mine.map(e -> "status=" + e.status().name() + "; obligations=" + e.obligations().size())
        .orElse("unavailable");
  }

  private String reportsAtRisk(String managerEmail) {
    // Employees whose manager = this manager's email_learnova (resolved by scope elsewhere)
    Long n = jdbc.queryForObject("""
        SELECT COUNT(DISTINCT p.id) FROM person p
        JOIN obligation_state os ON os.person_id = p.id
        WHERE p.manager_email = ? AND os.last_status = 'AtRisk'
        """, Long.class, managerEmail);
    return "atRisk=" + (n == null ? 0 : n);
  }

  private String reportsNonCompliant(String managerEmail) {
    Long n = jdbc.queryForObject("""
        SELECT COUNT(DISTINCT p.id) FROM person p
        JOIN obligation_state os ON os.person_id = p.id
        WHERE p.manager_email = ? AND os.last_status = 'NonCompliant'
        """, Long.class, managerEmail);
    return "nonCompliant=" + (n == null ? 0 : n);
  }

  private String teamCompliance(String managerEmail) {
    Long active = jdbc.queryForObject(
        "SELECT COUNT(*) FROM person WHERE manager_email=? AND is_active=TRUE",
        Long.class, managerEmail);
    return "team=" + (active == null ? 0 : active);
  }

  private String companyKpis() {
    var v = kpi.compute(new KpiService.KpiFilter(null, null, null, null));
    Object or = ((Map<?,?>) v.get("complianceRate")).get("obligationRate");
    return "obligationRate=" + or.toString() + "; averageHours=" + v.get("averageTrainingHours");
  }

  private String buCompliance() {
    Map<String,Object> v = kpi.compute(new KpiService.KpiFilter(null, null, null, null));
    return "byBu=" + v.get("complianceByBu").toString();
  }

  private String ifcamExceptions() {
    Long n = jdbc.queryForObject("SELECT COUNT(*) FROM diagnostic WHERE code LIKE 'ifcam.%'", Long.class);
    return "ifcam.exceptions=" + (n == null ? 0 : n);
  }

  private String paidApprovalsPending() {
    Long n = jdbc.queryForObject("""
        SELECT COUNT(*) FROM training_request r
        WHERE r.cost_eur > 0 AND r.state='Pending'
        """, Long.class);
    return "pending=" + (n == null ? 0 : n);
  }
}
