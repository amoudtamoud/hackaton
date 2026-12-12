package com.learnova.hub.agent;

import com.learnova.hub.agent.AgentContract.Employee;
import com.learnova.hub.agent.AgentContract.Item;
import com.learnova.hub.agent.AgentContract.Source;
import com.learnova.hub.compliance.ComplianceQueryService;
import com.learnova.hub.compliance.ComplianceService.EmployeeCompliance;
import com.learnova.hub.compliance.ComplianceService.EvaluatedObligation;
import com.learnova.hub.compliance.ComplianceStatus;
import com.learnova.hub.compliance.TrainingStatus;
import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import com.learnova.hub.security.ScopeService;
import java.text.Normalizer;
import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Predicate;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Read-only compliance data for the AI agents. The session's own token authorizes each call:
 * the scope parameter can only narrow what ScopeService allows, and an employee filter outside
 * the scope is refused the same way as an unknown employee.
 */
@RestController
@RequestMapping("/api/agent/compliance")
public class AgentComplianceController {
  static final String HR_FILE = "KLx360_Employee_ 18 Nov 2026 15_15.xlsx";

  private final ScopeService scope;
  private final ComplianceQueryService compliance;
  private final ReferenceDateProvider refs;
  private final PersonRepository persons;
  private final JdbcTemplate jdbc;

  public AgentComplianceController(ScopeService scope, ComplianceQueryService compliance,
                                   ReferenceDateProvider refs, PersonRepository persons,
                                   JdbcTemplate jdbc) {
    this.scope = scope; this.compliance = compliance; this.refs = refs;
    this.persons = persons; this.jdbc = jdbc;
  }

  /** The authorized people of a request, after its checks. */
  record Scoped(String scope, LocalDate referenceDate, String employeeId, Set<Long> people) {}

  Scoped authorize(String scopeName, String referenceDate, String employeeId) {
    LocalDate ref = refs.referenceDate();
    if (referenceDate != null && !referenceDate.equals(ref.toString())) {
      // Statuses are only evaluated on the configured reference date.
      throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY,
          "referenceDate differs from the configured reference date");
    }
    Set<Long> people = scope.peopleIn(scopeName);
    if (employeeId != null && !employeeId.isBlank()) {
      PersonRow target = persons.findByCode(employeeId.trim()).orElse(null);
      // Unknown and out-of-scope employees get the same answer.
      if (target == null || !people.contains(target.id())) {
        throw new ResponseStatusException(HttpStatus.FORBIDDEN, "employee outside the scope");
      }
      people = Set.of(target.id());
    }
    return new Scoped(scopeName, ref, blankToNull(employeeId), people);
  }

  @GetMapping("/status")
  public AgentContract.Summary status(@RequestParam String scope,
                                     @RequestParam(required = false) String referenceDate,
                                     @RequestParam(required = false) String employeeId) {
    Scoped s = authorize(scope, referenceDate, employeeId);
    var summary = compliance.summarize(compliance.evaluate(s.people()));
    var rate = summary.employeeRate();
    Map<ComplianceStatus, Long> c = summary.counts();
    String record = "employee-rate:" + s.scope() + ":" + s.referenceDate()
        + (s.employeeId() == null ? "" : ":" + s.employeeId());
    return new AgentContract.Summary(s.scope(), s.referenceDate(), s.employeeId(),
        summary.activeHeadcount(), c.get(ComplianceStatus.Compliant), c.get(ComplianceStatus.AtRisk),
        c.get(ComplianceStatus.NonCompliant), c.get(ComplianceStatus.Unresolved),
        c.get(ComplianceStatus.NotApplicable),
        rate.denominator() == 0 ? null : 100.0 * rate.numerator() / rate.denominator(),
        rate.numerator(), rate.denominator(), Source.calculation(record));
  }

  @GetMapping("/obligations")
  public AgentContract.Items obligations(@RequestParam String scope,
                                         @RequestParam(required = false) String referenceDate,
                                         @RequestParam(required = false) String employeeId) {
    return items(authorize(scope, referenceDate, employeeId), o -> true);
  }

  /** Mandatory training past its deadline, not completed. */
  @GetMapping("/overdue-trainings")
  public AgentContract.Items overdue(@RequestParam String scope,
                                     @RequestParam(required = false) String referenceDate,
                                     @RequestParam(required = false) String employeeId) {
    return items(authorize(scope, referenceDate, employeeId),
        o -> !o.isCertification() && o.compliance() == ComplianceStatus.NonCompliant);
  }

  /** Incomplete mandatory training due on the reference date or later. */
  @GetMapping("/upcoming-deadlines")
  public AgentContract.Items upcoming(@RequestParam String scope,
                                      @RequestParam(required = false) String referenceDate,
                                      @RequestParam(required = false) String employeeId) {
    LocalDate ref = refs.referenceDate();
    return items(authorize(scope, referenceDate, employeeId),
        o -> !o.isCertification() && o.training() != TrainingStatus.Completed
            && o.due() != null && !o.due().isBefore(ref));
  }

  /** Certifications that expired, or expire within the warning window. */
  @GetMapping("/expiring-certifications")
  public AgentContract.Items expiring(@RequestParam String scope,
                                      @RequestParam(required = false) String referenceDate,
                                      @RequestParam(required = false) String employeeId) {
    return items(authorize(scope, referenceDate, employeeId),
        o -> o.isCertification() && o.compliance() != ComplianceStatus.Compliant);
  }

  /** Employees whose overall status is at risk, with the obligations that cause it. */
  @GetMapping("/at-risk-employees")
  public AgentContract.Employees atRisk(@RequestParam String scope,
                                        @RequestParam(required = false) String referenceDate,
                                        @RequestParam(required = false) String employeeId) {
    Scoped s = authorize(scope, referenceDate, employeeId);
    Titles titles = titles();
    List<Employee> employees = new ArrayList<>();
    for (EmployeeCompliance e : sorted(compliance.evaluate(s.people()))) {
      if (e.status() != ComplianceStatus.AtRisk) continue;
      List<Item> causes = e.obligations().stream()
          .filter(o -> o.compliance() == ComplianceStatus.AtRisk)
          .map(o -> item(e, o, titles)).toList();
      employees.add(new Employee(e.code(), e.name(), AgentContract.status(e.status()), causes));
    }
    return new AgentContract.Employees(s.scope(), s.referenceDate(), s.employeeId(), employees);
  }

  /** Active people of the scope whose name, code or email matches the query. */
  @GetMapping("/employees")
  public AgentContract.Matches employees(@RequestParam String scope,
                                         @RequestParam(required = false) String referenceDate,
                                         @RequestParam(required = false) String query) {
    Scoped s = authorize(scope, referenceDate, null);
    String wanted = normalize(query == null ? "" : query);
    List<AgentContract.Match> matches = new ArrayList<>();
    if (!wanted.isBlank()) {
      for (PersonRow p : persons.findAll()) {
        if (!s.people().contains(p.id()) || !p.isActiveOn(s.referenceDate())) continue;
        if (matchesQuery(p, wanted)) {
          matches.add(new AgentContract.Match(p.learnovaCode(), p.fullName(), personSource(p)));
        }
      }
    }
    return new AgentContract.Matches(s.scope(), s.referenceDate(), null, matches);
  }

  private AgentContract.Items items(Scoped s, Predicate<EvaluatedObligation> keep) {
    Titles titles = titles();
    List<Item> items = new ArrayList<>();
    for (EmployeeCompliance e : sorted(compliance.evaluate(s.people()))) {
      e.obligations().stream().filter(keep)
          .sorted(Comparator.comparing(EvaluatedObligation::due,
              Comparator.nullsLast(Comparator.naturalOrder())))
          .forEach(o -> items.add(item(e, o, titles)));
    }
    return new AgentContract.Items(s.scope(), s.referenceDate(), s.employeeId(), items);
  }

  private Item item(EmployeeCompliance e, EvaluatedObligation o, Titles titles) {
    LocalDate ref = refs.referenceDate();
    List<String> missing = new ArrayList<>();
    if (o.due() == null) missing.add(o.isCertification() ? "expirationDate" : "dueDate");
    if (!o.isCertification() && o.durationHours() == null) missing.add("durationHours");
    String title = o.isCertification()
        ? titles.certifications().getOrDefault(o.courseId(), o.courseId())
        : titles.courses().getOrDefault(o.courseId(), o.courseId());
    return new Item(e.code() + ":" + o.courseId(), e.code(), e.name(), o.kind(), title, true,
        AgentContract.status(o.compliance()), o.due(),
        o.due() == null ? null : ChronoUnit.DAYS.between(ref, o.due()), o.completedOn(),
        o.durationHours(), o.renewalPending(), missing,
        Source.obligation(e.code(), o));
  }

  /** The HR row of a person, or the movement that created them. */
  private Source personSource(PersonRow p) {
    if (p.sourceRow() != null) return new Source(HR_FILE, p.sourceRow(), p.learnovaCode(), "HR_RECORD", null);
    List<String> movements = jdbc.queryForList(
        "SELECT movement_id FROM movement_applied WHERE person_id = ? ORDER BY movement_id",
        String.class, p.id());
    if (!movements.isEmpty()) {
      return new Source("Employee_Movements.csv", null, movements.get(0), "EMPLOYEE_MOVEMENT",
          movements.get(0));
    }
    return new Source("person", null, p.learnovaCode(), "HR_RECORD", null);
  }

  private record Titles(Map<String, String> courses, Map<String, String> certifications) {}

  private Titles titles() {
    Map<String, String> courses = new HashMap<>();
    jdbc.query("SELECT course_id, title FROM course",
        (org.springframework.jdbc.core.RowCallbackHandler) rs -> courses.put(rs.getString(1), rs.getString(2)));
    Map<String, String> certifications = new HashMap<>();
    jdbc.query("SELECT certification_id, name FROM certification",
        (org.springframework.jdbc.core.RowCallbackHandler) rs -> certifications.put(rs.getString(1), rs.getString(2)));
    return new Titles(courses, certifications);
  }

  private static List<EmployeeCompliance> sorted(List<EmployeeCompliance> evaluations) {
    return evaluations.stream().sorted(Comparator.comparing(EmployeeCompliance::code)).toList();
  }

  private static boolean matchesQuery(PersonRow p, String wanted) {
    if (wanted.equalsIgnoreCase(p.learnovaCode()) || wanted.equalsIgnoreCase(p.emailLearnova())) return true;
    String name = normalize(p.fullName());
    for (String token : wanted.split("\\s+")) {
      if (!(" " + name + " ").contains(" " + token + " ")) return false;
    }
    return true;
  }

  static String normalize(String text) {
    String plain = Normalizer.normalize(text == null ? "" : text, Normalizer.Form.NFKD)
        .replaceAll("\\p{M}", "");
    return plain.toLowerCase(Locale.ROOT).trim().replaceAll("\\s+", " ");
  }

  private static String blankToNull(String s) {
    return s == null || s.isBlank() ? null : s.trim();
  }
}
