package com.learnova.hub.compliance;

import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.*;
import java.util.stream.Collectors;

/**
 * Facade over {@link ObligationBuilder} + {@link ComplianceEvaluator} used by:
 *  - API controllers (dashboards),
 *  - AI tools (same numbers, {@code AnswerVerifier} enforces equality),
 *  - KPI service (for Compliance Rate KPIs).
 */
@Service
public class ComplianceService {

  private final ObligationBuilder obligations;
  private final ComplianceEvaluator evaluator;
  private final PersonRepository persons;
  private final JdbcTemplate jdbc;
  private final ReferenceDateProvider refs;

  public ComplianceService(ObligationBuilder obligations, ComplianceEvaluator evaluator,
                           PersonRepository persons, JdbcTemplate jdbc, ReferenceDateProvider refs) {
    this.obligations = obligations; this.evaluator = evaluator;
    this.persons = persons; this.jdbc = jdbc; this.refs = refs;
  }

  /** {@code bu}: canonical supported primary BU, or "Unknown". {@code code}: employee code. */
  public record EmployeeCompliance(
      long personId, String email, String bu,
      ComplianceStatus status,
      List<EvaluatedObligation> obligations,
      boolean internal,
      String code,
      String name
  ) {}

  /**
   * One training or certification obligation on the reference date. {@code courseId} is the
   * certification identifier for a certification; {@code training} is then null.
   */
  public record EvaluatedObligation(
      String courseId, LocalDate due, TrainingStatus training, ComplianceStatus compliance,
      String kind, LocalDate completedOn, Double durationHours,
      String sourceFile, Integer sourceRow, String recordId, boolean renewalPending
  ) {
    public static final String TRAINING = "TRAINING";
    public static final String CERTIFICATION = "CERTIFICATION";

    public boolean isCertification() {
      return CERTIFICATION.equals(kind);
    }
  }

  /** Evaluate every active person. Read-only: nothing is written. */
  public List<EmployeeCompliance> evaluateAll() {
    return evaluate(false);
  }

  /**
   * Evaluate and record each obligation's status, so that later changes can be notified.
   * Only initialization and workflows that change obligations call it, never a read.
   */
  public List<EmployeeCompliance> recordObligationStates() {
    return evaluate(true);
  }

  private List<EmployeeCompliance> evaluate(boolean record) {
    return refs.pinned(() -> evaluateWithParameters(record));
  }

  private List<EmployeeCompliance> evaluateWithParameters(boolean record) {
    List<Obligation> obs = obligations.buildAll();
    LocalDate ref = refs.referenceDate();
    Map<Long, List<Obligation>> byPerson = obs.stream()
        .collect(Collectors.groupingBy(Obligation::personId));
    Map<String, List<ComplianceEvaluator.ActivityRecord>> actsByPersonCourse = loadActivities();
    Map<Long, List<EvaluatedObligation>> certifications = certificationObligations(ref);
    BuDirectory bus = BuDirectory.load(jdbc);

    List<EmployeeCompliance> result = new ArrayList<>();
    for (PersonRow p : persons.active()) {
      if (!p.isActiveOn(ref)) continue;
      List<EvaluatedObligation> eobs = new ArrayList<>();
      for (Obligation o : byPerson.getOrDefault(p.id(), List.of())) {
        var acts = actsByPersonCourse.getOrDefault(p.id() + "|" + o.courseId(), List.of());
        TrainingStatus ts = evaluator.trainingStatus(acts, o.targetDate());
        ComplianceStatus cs = evaluator.obligationCompliance(ts, o.targetDate(), o.durationHours());
        if (record) evaluator.persistObligationState(p.id(), o.courseId(), cs, o.targetDate());
        LocalDate completedOn = acts.stream().map(ComplianceEvaluator.ActivityRecord::completedOn)
            .filter(d -> d != null && !d.isAfter(ref)).min(LocalDate::compareTo).orElse(null);
        eobs.add(new EvaluatedObligation(o.courseId(), o.targetDate(), ts, cs,
            EvaluatedObligation.TRAINING, completedOn, o.durationHours(), o.sourceFile(),
            o.sourceRow(), o.recordId(), false));
      }
      // §5.7: validated, role-relevant certifications are obligations of their own.
      eobs.addAll(certifications.getOrDefault(p.id(), List.of()));
      // §5.7: a missing or unsupported primary BU makes the person Unresolved.
      String bu = bus.canonical(p.businessUnit());
      String primary = bus.isSupported(bu) ? bu : null;
      ComplianceStatus emp = evaluator.employeeStatus(
          p.id(), primary,
          eobs.stream().map(EvaluatedObligation::compliance).toList());
      result.add(new EmployeeCompliance(p.id(), p.emailLearnova(),
          primary == null ? "Unknown" : primary,
          emp, eobs, "KLx_Int".equals(p.category()), p.learnovaCode(), p.fullName()));
    }
    return result;
  }

  private record Certification(String id, long personId, LocalDate obtained, LocalDate expires,
                               String state, boolean relevant, String replaces, String file,
                               Integer row) {
    boolean validated() {
      return "Validated".equalsIgnoreCase(state);
    }
  }

  /**
   * §5.7 certifications: only validated, role-relevant ones obtained by the reference date. A
   * certification stops counting once a validated renewal that explicitly replaces it counts;
   * a pending or rejected renewal never suspends it. Both records are kept.
   */
  private Map<Long, List<EvaluatedObligation>> certificationObligations(LocalDate ref) {
    List<Certification> all = jdbc.query("""
        SELECT certification_id, person_id, obtained_date, expiration_date, validation_state,
          role_relevant, replaces_id, source_file, source_row
        FROM certification WHERE person_id IS NOT NULL
        ORDER BY person_id, certification_id
        """, (rs, i) -> new Certification(rs.getString(1), rs.getLong(2),
            rs.getDate(3) == null ? null : rs.getDate(3).toLocalDate(),
            rs.getDate(4) == null ? null : rs.getDate(4).toLocalDate(),
            rs.getString(5), rs.getBoolean(6), rs.getString(7),
            rs.getString(8) == null ? "certification" : rs.getString(8),
            (Integer) rs.getObject(9)));
    List<Certification> counted = all.stream()
        .filter(c -> c.validated() && c.relevant()
            && (c.obtained() == null || !c.obtained().isAfter(ref)))
        .toList();
    Set<String> replaced = counted.stream().map(Certification::replaces)
        .filter(Objects::nonNull).collect(Collectors.toSet());
    Set<String> renewalPending = all.stream()
        .filter(c -> !c.validated() && c.replaces() != null && "Pending".equalsIgnoreCase(c.state()))
        .map(Certification::replaces).collect(Collectors.toSet());
    Map<Long, List<EvaluatedObligation>> out = new HashMap<>();
    for (Certification c : counted) {
      if (replaced.contains(c.id())) continue;
      ComplianceStatus cs = evaluator.certificationCompliance(true, true, c.expires());
      out.computeIfAbsent(c.personId(), k -> new ArrayList<>()).add(new EvaluatedObligation(
          c.id(), c.expires(), null, cs, EvaluatedObligation.CERTIFICATION, null, null,
          c.file(), c.row(), c.id(), renewalPending.contains(c.id())));
    }
    return out;
  }

  private Map<String, List<ComplianceEvaluator.ActivityRecord>> loadActivities() {
    Map<String, List<ComplianceEvaluator.ActivityRecord>> out = new HashMap<>();
    jdbc.query("""
        SELECT la.person_id, la.course_id, la.completed_at, la.progress_pct, la.observed_hours,
          la.completed
        FROM learning_activity la
        WHERE la.person_id IS NOT NULL AND la.course_id IS NOT NULL
        """,
        rs -> {
          while (rs.next()) {
            long pid = rs.getLong(1);
            String cid = rs.getString(2);
            java.sql.Timestamp ts = rs.getTimestamp(3);
            // NUMERIC columns are read as BigDecimal; null stays null (missing, not zero).
            Double prog = toDouble(rs.getBigDecimal(4));
            Double hrs  = toDouble(rs.getBigDecimal(5));
            // Only a completion the provider records counts as completion evidence.
            LocalDate done = ts == null || !rs.getBoolean(6) ? null : ts.toLocalDateTime().toLocalDate();
            out.computeIfAbsent(pid + "|" + cid, k -> new ArrayList<>())
                .add(new ComplianceEvaluator.ActivityRecord(done, prog, hrs));
          }
          return null;
        });
    return out;
  }

  private static Double toDouble(java.math.BigDecimal value) {
    return value == null ? null : value.doubleValue();
  }

  /** §5.7 "Obligation rate": compliant(incl. AtRisk) / total applicable. */
  public Rate obligationRate(List<EmployeeCompliance> evals) {
    long num = 0, den = 0;
    List<String> ids = new ArrayList<>();
    for (EmployeeCompliance ec : evals) {
      for (EvaluatedObligation ob : ec.obligations()) {
        den++;
        if (ob.compliance() != ComplianceStatus.NonCompliant) {
          num++;
          ids.add(ec.personId() + "|" + ob.courseId());
        }
      }
    }
    return Rate.of(num, den, ids);
  }

  /** §5.7 "Employee rate": concerned with no NC obligation / all concerned. */
  public Rate employeeRate(List<EmployeeCompliance> evals) {
    long num = 0, den = 0;
    List<String> ids = new ArrayList<>();
    for (EmployeeCompliance ec : evals) {
      if (ec.status() == ComplianceStatus.Unresolved || ec.status() == ComplianceStatus.NotApplicable) continue;
      den++;
      if (ec.status() != ComplianceStatus.NonCompliant) {
        num++;
        ids.add(String.valueOf(ec.personId()));
      }
    }
    return Rate.of(num, den, ids);
  }

  /** §5.7 "Training-level rate" for a given course_id. */
  public Rate trainingRate(String courseId, List<EmployeeCompliance> evals) {
    long num = 0, den = 0;
    List<String> ids = new ArrayList<>();
    for (EmployeeCompliance ec : evals) {
      for (EvaluatedObligation ob : ec.obligations()) {
        if (ob.isCertification() || !ob.courseId().equals(courseId)) continue;
        den++;
        if (ob.compliance() != ComplianceStatus.NonCompliant) {
          num++;
          ids.add(String.valueOf(ec.personId()));
        }
      }
    }
    return Rate.of(num, den, ids);
  }
}
