package com.learnova.hub.agent;

import com.learnova.hub.agent.AgentContract.Metric;
import com.learnova.hub.agent.AgentContract.Source;
import com.learnova.hub.compliance.ComplianceService;
import com.learnova.hub.compliance.ComplianceService.EmployeeCompliance;
import com.learnova.hub.compliance.ComplianceStatus;
import com.learnova.hub.compliance.Rate;
import com.learnova.hub.kpi.KpiService;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * KPIs for the Analytics agent. Every figure comes from {@link KpiService#measure}, the
 * calculation the dashboards use, for the people the session may see. Responses repeat the
 * query unchanged; rates are percentages with their numerator and denominator.
 */
@RestController
@RequestMapping("/api/agent/analytics")
public class AgentAnalyticsController {
  private static final int MAX_EVIDENCE_RECORDS = 20;
  private static final List<String> EVIDENCE_METRICS = List.of("IMPLEMENTATION_RATE",
      "EMPLOYEE_COMPLIANCE_RATE", "TRAINING_COMPLIANCE_RATE", "OBLIGATION_COMPLIANCE_RATE");

  private final AgentComplianceController compliance;
  private final KpiService kpis;
  private final ComplianceService complianceService;
  private final PersonRepository persons;
  private final JdbcTemplate jdbc;

  public AgentAnalyticsController(AgentComplianceController compliance, KpiService kpis,
                                  ComplianceService complianceService, PersonRepository persons,
                                  JdbcTemplate jdbc) {
    this.compliance = compliance; this.kpis = kpis; this.complianceService = complianceService;
    this.persons = persons; this.jdbc = jdbc;
  }

  /** One authorized query, measured once. */
  private record Measured(AgentContract.Query query, KpiService.Measures m) {}

  private Measured measure(String scope, String referenceDate, String startDate, String endDate,
                           String businessUnit, String population, String employeeId) {
    var scoped = compliance.authorize(scope, referenceDate, employeeId);
    Boolean internal = null;
    if (population != null) {
      if (!Set.of("INTERNAL", "EXTERNAL").contains(population)) {
        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "unknown population");
      }
      internal = "INTERNAL".equals(population);
    }
    LocalDate start = LocalDate.parse(startDate);
    LocalDate end = LocalDate.parse(endDate);
    if (start.isAfter(end)) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "empty interval");
    boolean organization = "COMPANY".equals(scope) && scoped.employeeId() == null;
    var m = kpis.measure(new KpiService.KpiFilter(businessUnit, internal, start, end),
        scoped.people(), organization);
    var query = new AgentContract.Query(scope, scoped.referenceDate(), start, end, businessUnit,
        population, scoped.employeeId());
    return new Measured(query, m);
  }

  private static Source source(Measured q, String metric) {
    return Source.calculation("kpi:" + metric + ":" + q.query().scope() + ":"
        + q.query().startDate() + ":" + q.query().endDate());
  }

  private static Metric count(Measured q, String metric, long value) {
    return new Metric(metric, (double) value, null, null, source(q, metric));
  }

  private static Metric percent(Measured q, String metric, Rate rate) {
    return Metric.percent(metric, rate, source(q, metric));
  }

  private List<Metric> requests(Measured q) {
    var m = q.m();
    return List.of(count(q, "TRAINING_REQUESTS", m.requests().size()),
        count(q, "APPROVED_REQUESTS", m.approved().size()),
        count(q, "PENDING_REQUESTS", m.pending().size()),
        count(q, "REJECTED_REQUESTS", m.rejected().size()));
  }

  private List<Metric> implementation(Measured q) {
    var m = q.m();
    return List.of(count(q, "APPROVED_REQUESTS", m.approved().size()),
        count(q, "IMPLEMENTED_TRAININGS", m.implemented().size()),
        percent(q, "IMPLEMENTATION_RATE", m.implementationRate()),
        count(q, "APPROVED_WITHOUT_QUALIFYING_ACTIVITY", m.approved().size() - m.implemented().size()),
        count(q, "APPROVED_WITHOUT_LINKED_ACTIVITY", m.approvedWithoutLinkedActivity().size()));
  }

  private List<Metric> status(Measured q) {
    var s = q.m().participationStatus();
    return List.of(count(q, "STATUS_COMPLETED", s.get("Completed")),
        count(q, "STATUS_NOT_COMPLETED", s.get("NotCompleted")),
        count(q, "STATUS_IN_PROGRESS", s.get("InProgress")),
        count(q, "STATUS_NOT_STARTED", s.get("NotStarted")),
        count(q, "INDIVIDUAL_PARTICIPATIONS", q.m().participations()));
  }

  private List<Metric> hours(Measured q) {
    var m = q.m();
    double total = m.observedHours().doubleValue();
    return List.of(new Metric("TOTAL_TRAINING_HOURS", total, null, null, source(q, "TOTAL_TRAINING_HOURS")),
        new Metric("AVERAGE_TRAINING_HOURS", m.averageHours(), total, (double) m.activeEmployees(),
            source(q, "AVERAGE_TRAINING_HOURS")),
        count(q, "ACTIVE_EMPLOYEES", m.activeEmployees()),
        count(q, "EMPLOYEES_WITHOUT_ACTIVITY", m.employeesWithoutActivity()),
        count(q, "RECORDS_MISSING_HOURS", m.recordsMissingHours()));
  }

  private List<Metric> participation(Measured q) {
    var m = q.m();
    return List.of(count(q, "DISTINCT_COURSES", m.distinctCourses()),
        count(q, "INDIVIDUAL_PARTICIPATIONS", m.participations()),
        count(q, "REPEATED_ATTEMPTS", m.repeatedAttempts()));
  }

  private List<Metric> complianceMetrics(Measured q) {
    var evals = q.m().evaluations();
    long unresolved = evals.stream().filter(e -> e.status() == ComplianceStatus.Unresolved).count();
    return List.of(percent(q, "EMPLOYEE_COMPLIANCE_RATE", complianceService.employeeRate(evals)),
        percent(q, "TRAINING_COMPLIANCE_RATE", trainingRate(evals)),
        percent(q, "OBLIGATION_COMPLIANCE_RATE", complianceService.obligationRate(evals)),
        count(q, "UNRESOLVED_EMPLOYEES", unresolved));
  }

  private static Rate trainingRate(List<EmployeeCompliance> evals) {
    long num = 0, den = 0;
    for (var e : evals) for (var o : e.obligations()) {
      if (o.isCertification()) continue;
      den++;
      if (o.compliance() != ComplianceStatus.NonCompliant) num++;
    }
    return Rate.of(num, den, List.of());
  }

  private static List<Metric> unique(List<Metric> metrics) {
    Map<String, Metric> out = new LinkedHashMap<>();
    metrics.forEach(m -> out.putIfAbsent(m.metric(), m));
    return new ArrayList<>(out.values());
  }

  // --- Endpoints -----------------------------------------------------------------------------

  @GetMapping("/kpi-overview")
  public Map<String, Object> overview(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId) {
    Measured q = measure(scope, referenceDate, startDate, endDate, businessUnit, population, employeeId);
    List<Metric> all = new ArrayList<>();
    all.addAll(requests(q));
    all.addAll(implementation(q));
    all.addAll(status(q));
    all.addAll(hours(q));
    all.addAll(participation(q));
    all.addAll(complianceMetrics(q));
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("query", q.query());
    out.put("metrics", unique(all));
    out.put("coverage", coverage(q));
    out.put("evidence", EVIDENCE_METRICS.stream().map(name -> evidence(q, name)).toList());
    return out;
  }

  @GetMapping("/training-requests")
  public AgentContract.Metrics trainingRequests(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId) {
    Measured q = measure(scope, referenceDate, startDate, endDate, businessUnit, population, employeeId);
    return new AgentContract.Metrics(q.query(), requests(q));
  }

  @GetMapping("/implementation-rate")
  public AgentContract.Metrics implementationRate(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId) {
    Measured q = measure(scope, referenceDate, startDate, endDate, businessUnit, population, employeeId);
    return new AgentContract.Metrics(q.query(), implementation(q));
  }

  @GetMapping("/training-status")
  public AgentContract.Metrics trainingStatus(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId) {
    Measured q = measure(scope, referenceDate, startDate, endDate, businessUnit, population, employeeId);
    return new AgentContract.Metrics(q.query(), status(q));
  }

  @GetMapping("/training-hours")
  public AgentContract.Metrics trainingHours(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId) {
    Measured q = measure(scope, referenceDate, startDate, endDate, businessUnit, population, employeeId);
    return new AgentContract.Metrics(q.query(), hours(q));
  }

  @GetMapping("/training-participation")
  public AgentContract.Metrics trainingParticipation(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId) {
    Measured q = measure(scope, referenceDate, startDate, endDate, businessUnit, population, employeeId);
    return new AgentContract.Metrics(q.query(), participation(q));
  }

  @GetMapping("/compliance-metrics")
  public AgentContract.Metrics complianceMetrics(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId) {
    Measured q = measure(scope, referenceDate, startDate, endDate, businessUnit, population, employeeId);
    return new AgentContract.Metrics(q.query(), complianceMetrics(q));
  }

  @GetMapping("/compliance-by-business-unit")
  public Map<String, Object> complianceByBusinessUnit(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId) {
    Measured q = measure(scope, referenceDate, startDate, endDate, businessUnit, population, employeeId);
    var evals = q.m().evaluations();
    Map<String, List<EmployeeCompliance>> groups = new TreeMap<>();
    evals.forEach(e -> groups.computeIfAbsent(e.bu(), k -> new ArrayList<>()).add(e));
    List<Map<String, Object>> rows = new ArrayList<>();
    groups.forEach((bu, members) -> {
      Map<String, Object> row = new LinkedHashMap<>();
      row.put("businessUnit", bu);
      row.put("activeHeadcount", members.size());
      row.put("unresolved", members.stream().filter(e -> e.status() == ComplianceStatus.Unresolved).count());
      row.put("compliance", Metric.percent("EMPLOYEE_COMPLIANCE_RATE",
          complianceService.employeeRate(members),
          Source.calculation("kpi:EMPLOYEE_COMPLIANCE_RATE:" + bu + ":" + q.query().referenceDate())));
      rows.add(row);
    });
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("query", q.query());
    out.put("activeHeadcount", evals.size());
    out.put("total", percent(q, "EMPLOYEE_COMPLIANCE_RATE", complianceService.employeeRate(evals)));
    out.put("businessUnits", rows);
    return out;
  }

  @GetMapping("/evidence")
  public Map<String, Object> evidence(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId, @RequestParam String metric) {
    if (!EVIDENCE_METRICS.contains(metric)) {
      throw new ResponseStatusException(HttpStatus.NOT_FOUND, "no record-level evidence for this metric");
    }
    return evidence(measure(scope, referenceDate, startDate, endDate, businessUnit, population,
        employeeId), metric);
  }

  @GetMapping("/data-coverage")
  public Map<String, Object> dataCoverage(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate, @RequestParam String startDate,
      @RequestParam String endDate, @RequestParam(required = false) String businessUnit,
      @RequestParam(required = false) String population,
      @RequestParam(required = false) String employeeId) {
    return coverage(measure(scope, referenceDate, startDate, endDate, businessUnit, population, employeeId));
  }

  // --- Coverage and evidence ------------------------------------------------------------------

  private Map<String, Object> coverage(Measured q) {
    List<Map<String, Object>> providers = new ArrayList<>();
    for (var c : q.m().coverage()) {
      Map<String, Object> p = new LinkedHashMap<>();
      p.put("provider", c.provider());
      p.put("coveredFrom", c.from());
      p.put("coveredTo", c.to());
      p.put("recordsMissingHours", c.missingHours());
      p.put("recordsWithoutDate", c.withoutDate());
      p.put("source", new Source(c.file(), null, "coverage:" + c.provider(), "IMPORT_DIAGNOSTIC", null));
      providers.add(p);
    }
    return Map.of("query", q.query(), "providers", providers);
  }

  private record Contribution(boolean counted, String employeeId, Source source) {}

  /** Records behind a rate: NOT_COUNTED first, at most 20, with the full totals. */
  private Map<String, Object> evidence(Measured q, String metric) {
    List<Contribution> all = switch (metric) {
      case "IMPLEMENTATION_RATE" -> implementationRecords(q.m());
      case "EMPLOYEE_COMPLIANCE_RATE" -> employeeRecords(q.m().evaluations());
      default -> obligationRecords(q.m().evaluations(), "OBLIGATION_COMPLIANCE_RATE".equals(metric));
    };
    long counted = all.stream().filter(Contribution::counted).count();
    List<Map<String, Object>> records = all.stream()
        .sorted(Comparator.comparing(Contribution::counted))
        .limit(MAX_EVIDENCE_RECORDS)
        .map(c -> {
          Map<String, Object> r = new LinkedHashMap<>();
          r.put("contribution", c.counted() ? "COUNTED" : "NOT_COUNTED");
          r.put("employeeId", c.employeeId());
          r.put("source", c.source());
          return r;
        }).toList();
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("query", q.query());
    out.put("metric", metric);
    out.put("counted", counted);
    out.put("notCounted", all.size() - counted);
    out.put("records", records);
    return out;
  }

  private List<Contribution> implementationRecords(KpiService.Measures m) {
    Map<String, Contribution> out = new LinkedHashMap<>();
    jdbc.query("""
        SELECT r.request_id, p.learnova_code, r.source_file, r.source_row FROM training_request r
        LEFT JOIN person p ON p.id = r.person_id ORDER BY r.request_id
        """, (RowCallbackHandler) rs -> {
          String id = rs.getString(1);
          if (!m.approved().contains(id)) return;
          String file = rs.getString(3) == null ? "training_request" : rs.getString(3);
          out.put(id, new Contribution(m.implemented().contains(id), rs.getString(2),
              new Source(file, (Integer) rs.getObject(4), id, "TRAINING_REQUEST", null)));
        });
    return new ArrayList<>(out.values());
  }

  private List<Contribution> employeeRecords(List<EmployeeCompliance> evals) {
    Map<Long, PersonRow> people = new HashMap<>();
    persons.findAll().forEach(p -> people.put(p.id(), p));
    List<Contribution> out = new ArrayList<>();
    for (var e : evals) {
      if (e.status() == ComplianceStatus.Unresolved || e.status() == ComplianceStatus.NotApplicable) continue;
      PersonRow p = people.get(e.personId());
      Source s = p != null && p.sourceRow() != null
          ? new Source(AgentComplianceController.HR_FILE, p.sourceRow(), e.code(), "HR_RECORD", null)
          : new Source("person", null, e.code(), "HR_RECORD", null);
      out.add(new Contribution(e.status() != ComplianceStatus.NonCompliant, e.code(), s));
    }
    return out;
  }

  private static List<Contribution> obligationRecords(List<EmployeeCompliance> evals,
                                                      boolean withCertifications) {
    List<Contribution> out = new ArrayList<>();
    for (var e : evals) for (var o : e.obligations()) {
      if (o.isCertification() && !withCertifications) continue;
      out.add(new Contribution(o.compliance() != ComplianceStatus.NonCompliant, e.code(),
          Source.obligation(e.code(), o)));
    }
    return out;
  }
}
