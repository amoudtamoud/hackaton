package com.learnova.hub.integrity;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.event.DomainEventPublisher;
import com.learnova.hub.integrity.IntegrityRules.Activity;
import com.learnova.hub.integrity.IntegrityRules.Signal;
import com.learnova.hub.integrity.IntegrityRules.Thresholds;
import com.learnova.hub.parameter.ParameterService;
import java.sql.Date;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

/**
 * Runs the detection rules over all learning activity and keeps the review state of each flag.
 * A re-scan never loses a reviewer's decision: a flag found again keeps its status, and a flag
 * no longer found is kept and marked as such. Flags have no effect on any other calculation.
 */
@Service
public class IntegrityService {
  public static final String P_BURST = "integrity.burst_min_completions";
  public static final String P_TOO_FAST = "integrity.too_fast_ratio";
  public static final String P_OVERLOAD = "integrity.day_overload_hours";

  public static final String OPEN = "OPEN", IN_REVIEW = "IN_REVIEW",
      CONFIRMED = "CONFIRMED", DISMISSED = "DISMISSED";
  static final Set<String> STATUSES = Set.of(OPEN, IN_REVIEW, CONFIRMED, DISMISSED);

  private final JdbcTemplate jdbc;
  private final ParameterService parameters;
  private final DomainEventPublisher events;
  private final ReferenceDateProvider refs;
  private final ObjectMapper json = new ObjectMapper();

  public IntegrityService(JdbcTemplate jdbc, ParameterService parameters,
                          DomainEventPublisher events, ReferenceDateProvider refs) {
    this.jdbc = jdbc; this.parameters = parameters; this.events = events; this.refs = refs;
  }

  // --- Thresholds ----------------------------------------------------------------------------

  public Thresholds thresholds() {
    Thresholds d = Thresholds.DEFAULTS;
    return new Thresholds(
        parameters.getInt(P_BURST, d.burstMinCompletions()),
        parameters.get(P_TOO_FAST).map(Double::parseDouble).orElse(d.tooFastRatio()),
        parameters.get(P_OVERLOAD).map(Double::parseDouble).orElse(d.dayOverloadHours()));
  }

  /** Audited through ParameterService. Takes effect at the next scan. */
  public Thresholds updateThresholds(Thresholds t, String actor) {
    if (t.burstMinCompletions() < 2 || t.burstMinCompletions() > 50
        || t.tooFastRatio() < 0.01 || t.tooFastRatio() > 0.9
        || t.dayOverloadHours() < 1 || t.dayOverloadHours() > 24) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "threshold out of range");
    }
    Thresholds before = thresholds();
    if (before.burstMinCompletions() != t.burstMinCompletions())
      parameters.set(P_BURST, String.valueOf(t.burstMinCompletions()), actor);
    if (before.tooFastRatio() != t.tooFastRatio())
      parameters.set(P_TOO_FAST, String.valueOf(t.tooFastRatio()), actor);
    if (before.dayOverloadHours() != t.dayOverloadHours())
      parameters.set(P_OVERLOAD, String.valueOf(t.dayOverloadHours()), actor);
    return thresholds();
  }

  // --- Scan ----------------------------------------------------------------------------------

  List<Activity> activities() {
    // Activity of the future relative to the reference date is ignored, as everywhere else.
    return jdbc.query("""
        SELECT la.source_natural_key, la.source, la.person_id, la.course_id,
               COALESCE(c.title, la.course_id) AS title,
               CAST(la.started_at AS DATE) AS started, CAST(la.completed_at AS DATE) AS completed,
               la.observed_hours, c.duration_hours
        FROM learning_activity la LEFT JOIN course c ON c.course_id = la.course_id
        WHERE la.person_id IS NOT NULL AND la.completed_at IS NOT NULL
          AND CAST(la.completed_at AS DATE) <= ?
        """, (rs, i) -> new Activity(
            rs.getString(1), rs.getString(2), rs.getLong(3), rs.getString(4), rs.getString(5),
            toDate(rs.getDate(6)), toDate(rs.getDate(7)),
            rs.getBigDecimal(8) == null ? null : rs.getBigDecimal(8).doubleValue(),
            rs.getBigDecimal(9) == null ? null : rs.getBigDecimal(9).doubleValue()),
        Date.valueOf(refs.referenceDate()));
  }

  public record ScanResult(String scannedAt, int detected, int added, int stillDetected,
                           int noLongerDetected, Map<String, Integer> byRule,
                           IntegrityRules.Coverage coverage, Thresholds thresholds) {}

  @Transactional
  public ScanResult scan(String actor, String role) {
    Thresholds t = thresholds();
    List<Activity> acts = activities();
    List<Signal> signals = IntegrityRules.detect(acts, t);

    Map<String, Long> existing = new HashMap<>();
    jdbc.query("SELECT flag_key, id FROM integrity_flag",
        rs -> { existing.put(rs.getString(1), rs.getLong(2)); });

    int added = 0, again = 0;
    Set<String> found = new HashSet<>();
    Map<String, Integer> byRule = new LinkedHashMap<>();
    IntegrityRules.ALL.forEach(r -> byRule.put(r, 0));
    for (Signal s : signals) {
      found.add(s.flagKey());
      byRule.merge(s.rule(), 1, Integer::sum);
      String evidence = write(s.evidence());
      if (existing.containsKey(s.flagKey())) {
        jdbc.update("""
            UPDATE integrity_flag SET summary=?, evidence=?, still_detected=TRUE,
                   last_scan_at=CURRENT_TIMESTAMP WHERE flag_key=?
            """, s.summary(), evidence, s.flagKey());
        again++;
      } else {
        jdbc.update("""
            INSERT INTO integrity_flag(flag_key, rule, person_id, activity_date, summary, evidence)
            VALUES (?,?,?,?,?,?)
            """, s.flagKey(), s.rule(), s.personId(),
            s.date() == null ? null : Date.valueOf(s.date()), s.summary(), evidence);
        added++;
      }
    }
    int gone = 0;
    for (var e : existing.entrySet()) {
      if (!found.contains(e.getKey())) {
        gone += jdbc.update("UPDATE integrity_flag SET still_detected=FALSE WHERE id=? AND still_detected",
            e.getValue());
      }
    }

    ScanResult result = new ScanResult(java.time.OffsetDateTime.now().toString(), signals.size(),
        added, again, gone, byRule, IntegrityRules.coverage(acts), t);
    jdbc.update("INSERT INTO integrity_scan(scanned_by, result) VALUES (?,?)", actor, write(result));
    events.publish("integrity.scanned", "integrity_scan", null, null,
        Map.of("detected", signals.size(), "added", added, "noLongerDetected", gone), actor, role);
    return result;
  }

  public Map<String, Object> lastScan() {
    List<Map<String, Object>> rows = jdbc.queryForList(
        "SELECT scanned_at, scanned_by, result FROM integrity_scan ORDER BY id DESC LIMIT 1");
    if (rows.isEmpty()) return null;
    Map<String, Object> r = rows.get(0);
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("scannedAt", iso(r.get("scanned_at")));
    out.put("scannedBy", r.get("scanned_by"));
    out.put("result", read(String.valueOf(r.get("result")), new TypeReference<Map<String, Object>>() {}));
    return out;
  }

  // --- Cases ---------------------------------------------------------------------------------

  public record Flag(long id, String rule, String date, String summary, Map<String, Object> evidence,
                     String status, boolean stillDetected, String decidedBy, String decidedAt,
                     String decisionComment) {}

  public record Person(long id, String employeeId, String name, String businessUnit, String jobTitle,
                       boolean active) {}

  public record Triage(String engine, String fallbackReason, String riskLevel, String summary,
                       List<String> benignExplanations, List<String> reviewerQuestions,
                       String model, String createdBy, String createdAt, boolean outdated) {}

  public record CaseSummary(Person person, String status, int flags, int undecided,
                            List<String> rules, String latestDate, String riskLevel,
                            String triageEngine, boolean triageOutdated) {}

  public record CaseDetail(Person person, String status, List<Flag> flags, Triage triage) {}

  public List<CaseSummary> cases() {
    Map<Long, List<Flag>> flags = flagsByPerson(null);
    Map<Long, Person> people = people(flags.keySet());
    Map<Long, Triage> triages = triages(flags);
    List<CaseSummary> out = new ArrayList<>();
    flags.forEach((pid, list) -> {
      Triage tr = triages.get(pid);
      List<Flag> detected = list.stream().filter(Flag::stillDetected).toList();
      List<Flag> basis = detected.isEmpty() ? list : detected;
      out.add(new CaseSummary(people.get(pid), caseStatus(basis), basis.size(),
          (int) basis.stream().filter(f -> isUndecided(f.status())).count(),
          basis.stream().map(Flag::rule).distinct().sorted().toList(),
          basis.stream().map(Flag::date).filter(java.util.Objects::nonNull).max(String::compareTo).orElse(null),
          tr == null ? null : tr.riskLevel(), tr == null ? null : tr.engine(),
          tr != null && tr.outdated()));
    });
    // Undecided first, then the most recent activity.
    out.sort(java.util.Comparator
        .comparing((CaseSummary c) -> c.undecided() == 0)
        .thenComparing(c -> c.latestDate() == null ? "" : c.latestDate(), java.util.Comparator.reverseOrder())
        .thenComparing(c -> c.person().employeeId()));
    return out;
  }

  /** Cases waiting in "To review" that this reviewer may decide: their own case is left out. */
  public int pendingFor(String reviewerEmail) {
    Integer n = jdbc.queryForObject("""
        SELECT COUNT(DISTINCT f.person_id) FROM integrity_flag f JOIN person p ON p.id = f.person_id
        WHERE f.status = 'OPEN' AND f.still_detected
          AND NOT (LOWER(p.email_learnova) = LOWER(?) OR LOWER(COALESCE(p.email, '')) = LOWER(?))
        """, Integer.class, reviewerEmail, reviewerEmail);
    return n == null ? 0 : n;
  }

  public CaseDetail caseOf(String employeeId) {
    Person p = personByCode(employeeId);
    List<Flag> list = flagsByPerson(p.id()).getOrDefault(p.id(), List.of());
    if (list.isEmpty()) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "no flag for this employee");
    Triage tr = triages(Map.of(p.id(), list)).get(p.id());
    List<Flag> detected = list.stream().filter(Flag::stillDetected).toList();
    return new CaseDetail(p, caseStatus(detected.isEmpty() ? list : detected), list, tr);
  }

  /** The flags an AI triage covers: those the latest scan still found. */
  static String flagIds(List<Flag> flags) {
    return flags.stream().filter(Flag::stillDetected).map(f -> String.valueOf(f.id())).sorted()
        .reduce((a, b) -> a + "," + b).orElse("");
  }

  static boolean isUndecided(String status) {
    return OPEN.equals(status) || IN_REVIEW.equals(status);
  }

  /** The case needs work while any of its flags is undecided. */
  static String caseStatus(List<Flag> flags) {
    if (flags.stream().anyMatch(f -> OPEN.equals(f.status()))) return OPEN;
    if (flags.stream().anyMatch(f -> IN_REVIEW.equals(f.status()))) return IN_REVIEW;
    if (flags.stream().anyMatch(f -> CONFIRMED.equals(f.status()))) return CONFIRMED;
    return DISMISSED;
  }

  // --- Decisions -----------------------------------------------------------------------------

  public record Decision(List<Long> flagIds, String status, String comment) {}

  /**
   * One decision for several flags of one person, all or nothing. Confirming, dismissing and
   * reopening need a comment; taking a flag into review does not.
   */
  @Transactional
  public CaseDetail decide(String employeeId, Decision d, String actor, String role) {
    Person p = personByCode(employeeId);
    if (isSelf(p, actor)) {
      // No one reviews their own activity: another Training user must decide.
      throw new ResponseStatusException(HttpStatus.FORBIDDEN, "you cannot review your own activity");
    }
    if (d == null || d.flagIds() == null || d.flagIds().isEmpty() || d.flagIds().size() > 500
        || d.status() == null || !STATUSES.contains(d.status())) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "flags and a valid status are required");
    }
    String comment = d.comment() == null ? "" : d.comment().trim();
    if (!IN_REVIEW.equals(d.status()) && comment.length() < 3) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "a comment is required for this decision");
    }
    if (comment.length() > 1000) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "the comment is limited to 1000 characters");
    }
    Map<Long, String> current = new HashMap<>();
    jdbc.query("SELECT id, status, person_id FROM integrity_flag WHERE person_id = ?", rs -> {
      current.put(rs.getLong(1), rs.getString(2));
    }, p.id());
    for (Long id : d.flagIds()) {
      String from = current.get(id);
      if (from == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "flag not in this case");
      if (!allowed(from, d.status())) {
        throw new ResponseStatusException(HttpStatus.CONFLICT, "flag " + id + " is already " + from);
      }
    }
    for (Long id : new java.util.TreeSet<>(d.flagIds())) {
      String from = current.get(id);
      jdbc.update("""
          UPDATE integrity_flag SET status=?, decided_by=?, decided_at=CURRENT_TIMESTAMP,
                 decision_comment=? WHERE id=?
          """, d.status(), actor, comment.isEmpty() ? null : comment, id);
      Map<String, Object> after = new LinkedHashMap<>();
      after.put("status", d.status());
      after.put("comment", comment.isEmpty() ? null : comment);
      events.publish("integrity.flag.decided", "integrity_flag", String.valueOf(id),
          Map.of("status", from), after, actor, role);
    }
    return caseOf(employeeId);
  }

  static boolean allowed(String from, String to) {
    return switch (to) {
      case IN_REVIEW -> OPEN.equals(from);
      case CONFIRMED, DISMISSED -> isUndecided(from);
      case OPEN -> CONFIRMED.equals(from) || DISMISSED.equals(from);
      default -> false;
    };
  }

  boolean isSelf(Person p, String actorEmail) {
    if (actorEmail == null) return false;
    Integer n = jdbc.queryForObject(
        "SELECT COUNT(*) FROM person WHERE id = ? AND (LOWER(email_learnova) = LOWER(?) OR LOWER(email) = LOWER(?))",
        Integer.class, p.id(), actorEmail, actorEmail);
    return n != null && n > 0;
  }

  // --- Storage helpers -----------------------------------------------------------------------

  Person personByCode(String employeeId) {
    List<Person> found = jdbc.query("""
        SELECT id, learnova_code, full_name, business_unit, job_title, is_active FROM person WHERE learnova_code = ?
        """, (rs, i) -> new Person(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4),
            rs.getString(5), rs.getBoolean(6)), employeeId == null ? "" : employeeId.trim());
    if (found.isEmpty()) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "unknown employee");
    return found.get(0);
  }

  private Map<Long, Person> people(Set<Long> ids) {
    Map<Long, Person> out = new HashMap<>();
    if (ids.isEmpty()) return out;
    jdbc.query("SELECT id, learnova_code, full_name, business_unit, job_title, is_active FROM person", rs -> {
      long id = rs.getLong(1);
      if (ids.contains(id)) out.put(id, new Person(id, rs.getString(2), rs.getString(3),
          rs.getString(4), rs.getString(5), rs.getBoolean(6)));
    });
    return out;
  }

  private Map<Long, List<Flag>> flagsByPerson(Long personId) {
    Map<Long, List<Flag>> out = new LinkedHashMap<>();
    String sql = """
        SELECT id, person_id, rule, activity_date, summary, evidence, status, still_detected,
               decided_by, decided_at, decision_comment
        FROM integrity_flag""" + (personId == null ? "" : " WHERE person_id = ?")
        + " ORDER BY activity_date DESC, id";
    Object[] args = personId == null ? new Object[0] : new Object[] { personId };
    jdbc.query(sql, rs -> {
      Date day = rs.getDate(4);
      Object decidedAt = rs.getObject(10);
      out.computeIfAbsent(rs.getLong(2), k -> new ArrayList<>()).add(new Flag(
          rs.getLong(1), rs.getString(3), day == null ? null : day.toLocalDate().toString(),
          rs.getString(5), read(rs.getString(6), new TypeReference<Map<String, Object>>() {}),
          rs.getString(7), rs.getBoolean(8), rs.getString(9),
          iso(decidedAt), rs.getString(11)));
    }, args);
    return out;
  }

  private Map<Long, Triage> triages(Map<Long, List<Flag>> flags) {
    Map<Long, Triage> out = new HashMap<>();
    jdbc.query("""
        SELECT person_id, flag_ids, engine, fallback_reason, risk_level, summary,
               benign_explanations, reviewer_questions, model, created_by, created_at
        FROM integrity_triage""", rs -> {
      long pid = rs.getLong(1);
      List<Flag> list = flags.get(pid);
      if (list == null) return;
      out.put(pid, new Triage(rs.getString(3), rs.getString(4), rs.getString(5), rs.getString(6),
          read(rs.getString(7), new TypeReference<List<String>>() {}),
          read(rs.getString(8), new TypeReference<List<String>>() {}),
          rs.getString(9), rs.getString(10), iso(rs.getObject(11)),
          !flagIds(list).equals(rs.getString(2))));
    });
    return out;
  }

  String write(Object o) {
    try { return json.writeValueAsString(o); }
    catch (JsonProcessingException e) { throw new IllegalStateException(e); }
  }

  <T> T read(String s, TypeReference<T> type) {
    try { return s == null ? null : json.readValue(s, type); }
    catch (JsonProcessingException e) { throw new IllegalStateException(e); }
  }

  /** A database timestamp as ISO-8601, which every browser parses. */
  static String iso(Object at) {
    if (at == null) return null;
    if (at instanceof java.sql.Timestamp ts) return ts.toInstant().toString();
    if (at instanceof java.time.OffsetDateTime odt) return odt.toInstant().toString();
    return at.toString();
  }

  private static LocalDate toDate(Date d) {
    return d == null ? null : d.toLocalDate();
  }
}
