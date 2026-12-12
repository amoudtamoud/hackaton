package com.learnova.hub.kpi;

import com.learnova.hub.compliance.BuDirectory;
import com.learnova.hub.compliance.ComplianceService;
import com.learnova.hub.compliance.ComplianceStatus;
import com.learnova.hub.compliance.Rate;
import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import java.math.BigDecimal;
import java.sql.Date;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.stereotype.Service;

/**
 * §5.8 KPIs. Deterministic, scoped, no invented trends.
 *
 * <p>{@link #measure} is the single calculation: dashboards and the AI agent API both use it,
 * for the people the caller is authorized to see. Scope: those people who are active on the
 * reference date, narrowed by the business unit (canonical name) and population of the filter.
 * Activity counts only when its person is in scope and its date is in the interval.
 *
 * <p>Training statuses are counted per individual participation (person and content), so that
 * they add up to the participations; further records of the same participation are reported as
 * repeated attempts. Missing hours stay unknown and are counted, never zero. Rates keep their
 * numerator and denominator (AT14) and are fractions (0.5 means 50%).
 */
@Service
public class KpiService {
  public static final List<String> TRAINING_STATUSES =
      List.of("Completed", "NotCompleted", "InProgress", "NotStarted");

  private final JdbcTemplate jdbc;
  private final ComplianceService compliance;
  private final ReferenceDateProvider refs;
  private final PersonRepository persons;

  public KpiService(JdbcTemplate jdbc, ComplianceService compliance, ReferenceDateProvider refs,
                    PersonRepository persons) {
    this.jdbc = jdbc; this.compliance = compliance; this.refs = refs; this.persons = persons;
  }

  /** {@code internal}: true for internal, false for external, null for both. */
  public record KpiFilter(String bu, Boolean internal, LocalDate from, LocalDate to) {
    public KpiFilter sanitize(ReferenceDateProvider r) {
      return new KpiFilter(bu, internal,
          from != null ? from : r.reportingIntervalStart(),
          to   != null ? to   : r.reportingIntervalEnd());
    }
  }

  /** One activity record in the interval, of a person in scope. */
  public record Activity(String source, long personId, String content, boolean completed,
                         BigDecimal progress, BigDecimal hours, LocalDate registrationEnd,
                         String file, Integer row) {}

  /** Coverage of one provider: the dates actually present, and the gaps. */
  public record Coverage(String provider, LocalDate from, LocalDate to, long records,
                         long missingHours, long withoutDate, String file) {}

  /** Everything the KPIs are made of, for one scope, filter and interval. */
  public record Measures(
      KpiFilter filter, LocalDate referenceDate, Set<Long> people, boolean includesUnidentified,
      Set<String> requests, Set<String> approved, Set<String> pending, Set<String> rejected,
      Set<String> implemented, Set<String> approvedWithoutLinkedActivity,
      Map<String, Long> participationStatus, long participations, long activityRecords,
      long distinctCourses, BigDecimal observedHours, long recordsMissingHours,
      long employeesWithoutActivity, List<Coverage> coverage,
      List<ComplianceService.EmployeeCompliance> evaluations) {

    public int activeEmployees() {
      return people.size();
    }

    public long repeatedAttempts() {
      return activityRecords - participations;
    }

    public Rate implementationRate() {
      return Rate.of(implemented.size(), approved.size(), new ArrayList<>(new TreeSet<>(implemented)));
    }

    /** Observed hours per active person in scope; null when nobody is in scope. */
    public Double averageHours() {
      return people.isEmpty() ? null : observedHours.doubleValue() / people.size();
    }
  }

  /** Dashboard figures for everyone the filter covers. */
  public Map<String,Object> compute(KpiFilter raw) {
    return compute(raw, null, true);
  }

  /**
   * Dashboard figures for the authorized people only ({@code null}: everyone, for Training).
   * Requests of unidentified people count only for an unfiltered organization-wide view.
   */
  public Map<String,Object> compute(KpiFilter raw, Set<Long> authorized, boolean organization) {
    Measures m = measure(raw, authorized, organization);
    Map<String,Object> r = new LinkedHashMap<>();
    r.put("referenceDate", m.referenceDate());
    r.put("coverage", m.coverage());
    r.put("filter", Map.of("from", m.filter().from(), "to", m.filter().to(),
        "bu", m.filter().bu() == null ? "all" : m.filter().bu(),
        "internal", m.filter().internal() == null ? "all" : m.filter().internal()));
    r.put("activeEmployees", m.activeEmployees());
    r.put("trainingRequests", (long) m.requests().size());
    r.put("approvedRequests", (long) m.approved().size());
    r.put("implementedTrainings", (long) m.implemented().size());
    r.put("implementationRate", m.implementationRate());
    r.put("trainingStatus", m.participationStatus());
    r.put("totalTrainingHours", Map.of("value", m.observedHours().doubleValue(),
        "missing_hours_records", m.recordsMissingHours()));
    Map<String,Object> average = new LinkedHashMap<>();
    average.put("value", m.averageHours());
    average.put("observedHours", m.observedHours().doubleValue());
    average.put("activeEmployees", m.activeEmployees());
    r.put("averageTrainingHours", average);
    r.put("distinctCourses", m.distinctCourses());
    r.put("individualParticipations", m.participations());
    r.put("repeatedAttempts", m.repeatedAttempts());
    r.put("employeesWithoutActivity", m.employeesWithoutActivity());
    var evals = m.evaluations();
    r.put("complianceRate", Map.of(
        "obligationRate", compliance.obligationRate(evals),
        "employeeRate",   compliance.employeeRate(evals)));
    r.put("obligationStatus", obligationStatus(evals));
    r.put("complianceByBu", byBu(evals));
    return r;
  }

  public Measures measure(KpiFilter raw, Set<Long> authorized, boolean organization) {
    KpiFilter f = raw.sanitize(refs);
    LocalDate ref = refs.referenceDate();
    BuDirectory bus = BuDirectory.load(jdbc);
    String wantedBu = bus.canonical(f.bu());
    Set<Long> scope = new HashSet<>();
    for (PersonRow p : persons.active()) {
      if (authorized != null && !authorized.contains(p.id())) continue;
      if (p.isActiveOn(ref) && matches(bus.canonical(p.businessUnit()), p.category(), wantedBu, f)) {
        scope.add(p.id());
      }
    }
    boolean unfiltered = organization && f.bu() == null && f.internal() == null;
    List<Activity> activities = activitiesInInterval(f, scope);

    // Participations: one per person and content, with the most advanced status of its records.
    Map<String, String> statusOf = new HashMap<>();
    Set<String> courses = new HashSet<>();
    Set<Long> active = new HashSet<>();
    BigDecimal hours = BigDecimal.ZERO;
    long missing = 0;
    for (Activity a : activities) {
      String key = a.personId() + "/" + a.source() + "/" + a.content();
      statusOf.merge(key, statusOf(a, ref), KpiService::moreAdvanced);
      courses.add(a.source() + "/" + a.content());
      active.add(a.personId());
      if (a.hours() == null) missing++; else hours = hours.add(a.hours());
    }
    Map<String, Long> statuses = new LinkedHashMap<>();
    for (String s : TRAINING_STATUSES) statuses.put(s, 0L);
    statusOf.values().forEach(s -> statuses.merge(s, 1L, Long::sum));

    Map<String, String> requestStates = requestsInInterval(f, scope, unfiltered);
    Set<String> approved = filterState(requestStates, "Approved");
    Set<String> linked = new HashSet<>();
    Set<String> qualifying = new HashSet<>();
    jdbc.query("""
        SELECT request_id, (progress_pct > 0 OR completed = TRUE OR observed_hours > 0)
        FROM learning_activity WHERE request_id IS NOT NULL
        """, (RowCallbackHandler) rs -> {
          linked.add(rs.getString(1));
          if (rs.getBoolean(2)) qualifying.add(rs.getString(1));
        });
    Set<String> implemented = new TreeSet<>(approved);
    implemented.retainAll(qualifying);
    Set<String> withoutLinked = new TreeSet<>(approved);
    withoutLinked.removeAll(linked);

    long withoutActivity = scope.stream().filter(id -> !active.contains(id)).count();
    var evaluations = compliance.evaluateAll().stream()
        .filter(e -> scope.contains(e.personId())).toList();
    return new Measures(f, ref, scope, unfiltered, requestStates.keySet(), approved,
        filterState(requestStates, "Pending"), filterState(requestStates, "Rejected"),
        implemented, withoutLinked, statuses, statusOf.size(), activities.size(), courses.size(),
        hours, missing, withoutActivity, coverage(scope, unfiltered), evaluations);
  }

  private static Set<String> filterState(Map<String, String> states, String state) {
    Set<String> out = new TreeSet<>();
    states.forEach((id, s) -> { if (state.equals(s)) out.add(id); });
    return out;
  }

  private static boolean matches(String bu, String category, String wantedBu, KpiFilter f) {
    if (wantedBu != null && !wantedBu.equalsIgnoreCase(bu)) return false;
    if (f.internal() != null && f.internal() != "KLx_Int".equals(category)) return false;
    return true;
  }

  private List<Activity> activitiesInInterval(KpiFilter f, Set<Long> scope) {
    List<Activity> out = new ArrayList<>();
    jdbc.query("""
        SELECT source, person_id, COALESCE(provider_content_id, course_id), completed, progress_pct,
          observed_hours, registration_end, source_file, source_row
        FROM learning_activity
        WHERE person_id IS NOT NULL AND activity_date >= ? AND activity_date <= ?
        ORDER BY id
        """, (RowCallbackHandler) rs -> {
          long person = rs.getLong(2);
          if (!scope.contains(person)) return;
          java.sql.Date end = rs.getDate(7);
          out.add(new Activity(rs.getString(1), person, rs.getString(3), rs.getBoolean(4),
              rs.getBigDecimal(5), rs.getBigDecimal(6), end == null ? null : end.toLocalDate(),
              rs.getString(8), (Integer) rs.getObject(9)));
        }, Date.valueOf(f.from()), Date.valueOf(f.to()));
    return out;
  }

  /** Requests created in the interval, by request identifier, with their derived state. */
  private Map<String, String> requestsInInterval(KpiFilter f, Set<Long> scope, boolean unfiltered) {
    Map<String, String> out = new TreeMap<>();
    jdbc.query("""
        SELECT request_id, person_id, state FROM training_request
        WHERE created_at >= ? AND created_at < ?
        """, (RowCallbackHandler) rs -> {
          long person = rs.getLong(2);
          boolean known = !rs.wasNull();
          if (known ? scope.contains(person) : unfiltered) out.put(rs.getString(1), rs.getString(3));
        }, Date.valueOf(f.from()), Date.valueOf(f.to().plusDays(1)));
    return out;
  }

  /** Exclusive status of one activity record (§5.8). */
  private static String statusOf(Activity a, LocalDate ref) {
    if (a.completed()) return "Completed";
    if (a.registrationEnd() != null && a.registrationEnd().isBefore(ref)) return "NotCompleted";
    if (positive(a.progress()) || positive(a.hours())) return "InProgress";
    return "NotStarted";
  }

  /** Completed, then In Progress, then Not Completed, then Not Started. */
  private static String moreAdvanced(String a, String b) {
    List<String> order = List.of("Completed", "InProgress", "NotCompleted", "NotStarted");
    return order.indexOf(a) <= order.indexOf(b) ? a : b;
  }

  private static Map<String,Long> obligationStatus(List<ComplianceService.EmployeeCompliance> evals) {
    Map<String,Long> out = new LinkedHashMap<>();
    for (ComplianceStatus s : ComplianceStatus.values()) out.put(s.name(), 0L);
    for (var e : evals) {
      for (var o : e.obligations()) out.merge(o.compliance().name(), 1L, Long::sum);
    }
    return out;
  }

  /** Activity dates actually present, by provider, for the people in scope. */
  private List<Coverage> coverage(Set<Long> scope, boolean everyone) {
    List<Coverage> out = new ArrayList<>();
    Map<String, long[]> counts = new TreeMap<>();
    Map<String, LocalDate[]> dates = new HashMap<>();
    Map<String, String> files = new HashMap<>();
    jdbc.query("""
        SELECT source, person_id, activity_date, observed_hours IS NULL, source_file
        FROM learning_activity
        """, (RowCallbackHandler) rs -> {
          long person = rs.getLong(2);
          boolean known = !rs.wasNull();
          if (!(known ? scope.contains(person) : everyone)) return;
          String source = rs.getString(1);
          long[] c = counts.computeIfAbsent(source, k -> new long[3]);
          c[0]++;
          if (rs.getBoolean(4)) c[1]++;
          java.sql.Date d = rs.getDate(3);
          if (d == null) {
            c[2]++;
          } else {
            LocalDate[] range = dates.computeIfAbsent(source, k -> new LocalDate[2]);
            LocalDate day = d.toLocalDate();
            if (range[0] == null || day.isBefore(range[0])) range[0] = day;
            if (range[1] == null || day.isAfter(range[1])) range[1] = day;
          }
          files.putIfAbsent(source, rs.getString(5));
        });
    counts.forEach((source, c) -> {
      LocalDate[] range = dates.getOrDefault(source, new LocalDate[2]);
      out.add(new Coverage(source, range[0], range[1], c[0], c[1], c[2], files.get(source)));
    });
    return out;
  }

  private static boolean positive(BigDecimal value) {
    return value != null && value.signum() > 0;
  }

  private Map<String,Object> byBu(List<ComplianceService.EmployeeCompliance> evals) {
    Map<String, List<ComplianceService.EmployeeCompliance>> g = new TreeMap<>();
    for (var e : evals) g.computeIfAbsent(e.bu(), k -> new ArrayList<>()).add(e);
    Map<String,Object> out = new LinkedHashMap<>();
    for (var e : g.entrySet()) {
      out.put(e.getKey(), Map.of(
          "obligationRate", compliance.obligationRate(e.getValue()),
          "employeeRate",   compliance.employeeRate(e.getValue()),
          "count", e.getValue().size()));
    }
    return out;
  }
}
