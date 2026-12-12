package com.learnova.hub.agent;

import com.learnova.hub.agent.AgentContract.Source;
import com.learnova.hub.compliance.ComplianceEvaluator;
import com.learnova.hub.compliance.ComplianceQueryService;
import com.learnova.hub.compliance.ComplianceStatus;
import com.learnova.hub.compliance.TrainingStatus;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import com.learnova.hub.security.ScopeService;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Learning data of one authorized employee for the Learning agent: profile, catalogue, history,
 * mandatory gaps, paths, certifications and platform access. Ranking stays in the AI service.
 * Values are those recorded: skills come only from the HR register, and an entitlement is
 * never derived from activity.
 */
@RestController
@RequestMapping("/api/agent/learning")
public class AgentLearningController {
  static final List<String> PAID_TRAINING_STEPS = com.learnova.hub.approval.ApprovalService.STEPS;

  private final AgentComplianceController compliance;
  private final ComplianceQueryService complianceQuery;
  private final ComplianceEvaluator evaluator;
  private final ScopeService scope;
  private final PersonRepository persons;
  private final JdbcTemplate jdbc;

  public AgentLearningController(AgentComplianceController compliance,
                                 ComplianceQueryService complianceQuery,
                                 ComplianceEvaluator evaluator, ScopeService scope,
                                 PersonRepository persons, JdbcTemplate jdbc) {
    this.compliance = compliance; this.complianceQuery = complianceQuery;
    this.evaluator = evaluator; this.scope = scope; this.persons = persons; this.jdbc = jdbc;
  }

  /** The one employee of a request; for PERSONAL, the session's own person. */
  private record Target(AgentComplianceController.Scoped scoped, PersonRow person) {}

  private Target target(String scopeName, String referenceDate, String employeeId) {
    if (!"PERSONAL".equals(scopeName) && (employeeId == null || employeeId.isBlank())) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "employeeId is required");
    }
    var scoped = compliance.authorize(scopeName, referenceDate, employeeId);
    PersonRow person = scoped.employeeId() == null ? scope.currentPerson()
        : persons.findByCode(scoped.employeeId()).orElseThrow();
    return new Target(scoped, person);
  }

  private static Map<String, Object> envelope(Target t) {
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("scope", t.scoped().scope());
    out.put("referenceDate", t.scoped().referenceDate());
    out.put("employeeId", t.scoped().employeeId());
    return out;
  }

  // --- Endpoints -----------------------------------------------------------------------------

  @GetMapping("/recommendation-context")
  public Map<String, Object> context(@RequestParam String scope,
                                     @RequestParam(required = false) String referenceDate,
                                     @RequestParam(required = false) String employeeId,
                                     @RequestParam(required = false) String keywords) {
    Target t = target(scope, referenceDate, employeeId);
    Courses courses = courses();
    Map<String, Object> out = envelope(t);
    out.put("profile", profile(t.person()));
    out.put("courses", courses.list());
    out.put("truncated", false);
    out.put("approvalPolicy", approvalPolicy());
    out.put("records", records(t.person(), courses));
    out.put("assignments", assignments(t, courses));
    out.put("paths", paths(t.person(), courses, t.scoped().referenceDate()));
    out.put("certifications", certifications(t.person()));
    out.put("access", access(t.person(), courses));
    return out;
  }

  @GetMapping("/profile")
  public Map<String, Object> profile(@RequestParam String scope,
                                     @RequestParam(required = false) String referenceDate,
                                     @RequestParam(required = false) String employeeId) {
    Target t = target(scope, referenceDate, employeeId);
    Map<String, Object> out = envelope(t);
    out.put("profile", profile(t.person()));
    return out;
  }

  @GetMapping("/history")
  public Map<String, Object> history(@RequestParam String scope,
                                     @RequestParam(required = false) String referenceDate,
                                     @RequestParam(required = false) String employeeId) {
    Target t = target(scope, referenceDate, employeeId);
    Map<String, Object> out = envelope(t);
    out.put("records", records(t.person(), courses()));
    return out;
  }

  @GetMapping("/paths")
  public Map<String, Object> paths(@RequestParam String scope,
                                   @RequestParam(required = false) String referenceDate,
                                   @RequestParam(required = false) String employeeId) {
    Target t = target(scope, referenceDate, employeeId);
    Map<String, Object> out = envelope(t);
    out.put("paths", paths(t.person(), courses(), t.scoped().referenceDate()));
    return out;
  }

  @GetMapping("/certifications")
  public Map<String, Object> certifications(@RequestParam String scope,
                                            @RequestParam(required = false) String referenceDate,
                                            @RequestParam(required = false) String employeeId) {
    Target t = target(scope, referenceDate, employeeId);
    Map<String, Object> out = envelope(t);
    out.put("certifications", certifications(t.person()));
    return out;
  }

  @GetMapping("/platform-access")
  public Map<String, Object> platformAccess(@RequestParam String scope,
                                            @RequestParam(required = false) String referenceDate,
                                            @RequestParam(required = false) String employeeId) {
    Target t = target(scope, referenceDate, employeeId);
    Map<String, Object> out = envelope(t);
    out.put("access", access(t.person(), courses()));
    return out;
  }

  /** Catalogue search. Limits apply to each course; keywords match title or category. */
  @GetMapping("/catalogue")
  public Map<String, Object> catalogue(@RequestParam String scope,
                                       @RequestParam(required = false) String referenceDate,
                                       @RequestParam(required = false) String keywords,
                                       @RequestParam(required = false) Double maxDurationHours,
                                       @RequestParam(required = false) Double maxCostEur,
                                       @RequestParam(required = false) Boolean freeOnly,
                                       @RequestParam(required = false) String provider) {
    var scoped = compliance.authorize(scope, referenceDate, null);
    List<String> wanted = keywords == null ? List.of() : Arrays.stream(keywords.split(","))
        .map(AgentComplianceController::normalize).filter(k -> !k.isBlank()).toList();
    List<Map<String, Object>> kept = new ArrayList<>();
    for (Map<String, Object> c : courses().list()) {
      String text = AgentComplianceController.normalize(c.get("title") + " " + c.get("category"));
      if (!wanted.isEmpty() && wanted.stream().noneMatch(text::contains)) continue;
      Double hours = (Double) c.get("durationHours");
      Double cost = (Double) c.get("costEur");
      if (maxDurationHours != null && hours != null && hours > maxDurationHours) continue;
      if (maxCostEur != null && cost != null && cost > maxCostEur) continue;
      if (Boolean.TRUE.equals(freeOnly) && (cost == null || cost > 0)) continue;
      if (provider != null && !provider.equalsIgnoreCase((String) c.get("provider"))) continue;
      kept.add(c);
    }
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("scope", scoped.scope());
    out.put("referenceDate", scoped.referenceDate());
    out.put("employeeId", null);
    out.put("courses", kept);
    out.put("truncated", false);
    out.put("approvalPolicy", approvalPolicy());
    return out;
  }

  // --- Sections ------------------------------------------------------------------------------

  private Map<String, Object> profile(PersonRow p) {
    Map<String, Object> profile = new LinkedHashMap<>();
    profile.put("employeeId", p.learnovaCode());
    profile.put("role", p.role());
    profile.put("jobTitle", p.jobTitle());
    Map<String, Object> hr = jdbc.queryForList(
        "SELECT profile, seniority, hard_skills, soft_skills FROM person_profile WHERE person_id = ?",
        p.id()).stream().findFirst().orElse(Map.of());
    profile.put("profile", hr.get("profile"));
    profile.put("seniority", hr.get("seniority"));
    profile.put("hardSkills", list((String) hr.get("hard_skills")));
    profile.put("softSkills", list((String) hr.get("soft_skills")));
    profile.put("source", personSource(p));
    return profile;
  }

  private static List<String> list(String text) {
    if (text == null || text.isBlank()) return null;
    return Arrays.stream(text.split("[,;|]")).map(String::trim).filter(s -> !s.isEmpty()).toList();
  }

  private Source personSource(PersonRow p) {
    return p.sourceRow() != null
        ? new Source(AgentComplianceController.HR_FILE, p.sourceRow(), p.learnovaCode(), "HR_RECORD", null)
        : new Source("person", null, p.learnovaCode(), "HR_RECORD", null);
  }

  /** The catalogue, with lookups by course and by provider content. */
  private record Courses(List<Map<String, Object>> list, Map<String, Map<String, Object>> byId) {}

  private Courses courses() {
    List<Map<String, Object>> list = new ArrayList<>();
    Map<String, Map<String, Object>> byId = new HashMap<>();
    jdbc.query("""
        SELECT course_id, provider, provider_content_id, title, category, duration_hours, cost_eur,
          active, url, source_file, source_row, description
        FROM course ORDER BY course_id
        """, (RowCallbackHandler) rs -> {
          Map<String, Object> c = new LinkedHashMap<>();
          String id = rs.getString(1);
          String provider = rs.getString(2);
          c.put("provider", provider == null ? "Unknown" : provider);
          c.put("contentId", rs.getString(3) == null ? id : rs.getString(3));
          c.put("courseId", id);
          c.put("title", rs.getString(4));
          c.put("active", rs.getBoolean(8));
          c.put("description", rs.getString(12));
          c.put("category", rs.getString(5));
          c.put("skills", List.of());
          c.put("targetRoles", List.of());
          c.put("durationHours", number(rs.getBigDecimal(6)));
          c.put("costEur", number(rs.getBigDecimal(7)));
          c.put("externalUrl", rs.getString(9));
          c.put("prerequisites", List.of());
          String file = rs.getString(10) == null ? "course" : rs.getString(10);
          c.put("source", new Source(file, (Integer) rs.getObject(11), id, "TRAINING_CATALOGUE", null));
          list.add(c);
          byId.put(id, c);
        });
    return new Courses(list, byId);
  }

  private static Double number(BigDecimal value) {
    return value == null ? null : value.doubleValue();
  }

  private static Map<String, Object> approvalPolicy() {
    return Map.of("paidTrainingSteps", PAID_TRAINING_STEPS,
        "source", new Source("approval-policy", null, String.join(">", PAID_TRAINING_STEPS),
            "APPROVAL_POLICY", null));
  }

  /** Learning activity of the person, from every provider. */
  private List<Map<String, Object>> records(PersonRow p, Courses courses) {
    List<Map<String, Object>> out = new ArrayList<>();
    jdbc.query("""
        SELECT source, provider_content_id, course_id, content_title, completed, completed_at,
          progress_pct, observed_hours, source_file, source_row, record_id, source_natural_key,
          payload->>'Provider'
        FROM learning_activity WHERE person_id = ? ORDER BY id
        """, (RowCallbackHandler) rs -> {
          String course = rs.getString(3);
          String content = rs.getString(2) != null ? rs.getString(2) : course;
          if (content == null) return;
          Map<String, Object> known = course == null ? null : courses.byId().get(course);
          String provider = rs.getString(13) != null ? rs.getString(13)
              : "Supplementary".equals(rs.getString(1)) && known != null ? (String) known.get("provider")
              : rs.getString(1);
          String title = rs.getString(4) != null ? rs.getString(4)
              : known != null ? (String) known.get("title") : content;
          BigDecimal progress = rs.getBigDecimal(7);
          BigDecimal hours = rs.getBigDecimal(8);
          boolean completed = rs.getBoolean(5);
          String status = completed ? "COMPLETED"
              : (progress != null && progress.signum() > 0) || (hours != null && hours.signum() > 0)
                  ? "IN_PROGRESS" : "NOT_STARTED";
          java.sql.Timestamp done = rs.getTimestamp(6);
          Map<String, Object> r = new LinkedHashMap<>();
          r.put("provider", provider);
          r.put("contentId", content);
          r.put("employeeId", p.learnovaCode());
          r.put("title", title);
          r.put("status", status);
          r.put("completedOn", completed && done != null ? done.toLocalDateTime().toLocalDate() : null);
          r.put("observedHours", number(hours));
          r.put("source", new Source(rs.getString(9), (Integer) rs.getObject(10),
              rs.getString(11) != null ? rs.getString(11) : rs.getString(12), "LEARNING_ACTIVITY", null));
          out.add(r);
        }, p.id());
    return out;
  }

  /** Mandatory obligations (PIFOR and assignments), then other assignments of the person. */
  private List<Map<String, Object>> assignments(Target t, Courses courses) {
    PersonRow p = t.person();
    List<Map<String, Object>> out = new ArrayList<>();
    Set<String> mandatory = new HashSet<>();
    for (var e : complianceQuery.evaluate(Set.of(p.id()))) {
      for (var o : e.obligations()) {
        if (o.isCertification()) continue;
        Map<String, Object> course = courses.byId().get(o.courseId());
        if (course == null) continue;
        mandatory.add(o.courseId());
        out.add(assignment(p, course, true, o.training() == TrainingStatus.Completed, o.due(),
            Source.obligation(e.code(), o)));
      }
    }
    jdbc.query("""
        SELECT course_id, target_date, source_file, source_row, assignment_uid
        FROM assignment WHERE person_id = ? AND mandatory = FALSE AND status = 'Active'
        ORDER BY assignment_uid
        """, (RowCallbackHandler) rs -> {
          String id = rs.getString(1);
          Map<String, Object> course = courses.byId().get(id);
          if (course == null || mandatory.contains(id)) return;
          java.sql.Date due = rs.getDate(2);
          String file = rs.getString(3) == null ? "assignment" : rs.getString(3);
          out.add(assignment(p, course, false, completed(p.id(), id, t.scoped().referenceDate()),
              due == null ? null : due.toLocalDate(),
              new Source(file, (Integer) rs.getObject(4), rs.getString(5), "TRAINING_ASSIGNMENT", null)));
        }, p.id());
    return out;
  }

  private static Map<String, Object> assignment(PersonRow p, Map<String, Object> course,
                                                boolean mandatory, boolean completed,
                                                LocalDate due, Source source) {
    Map<String, Object> a = new LinkedHashMap<>();
    a.put("provider", course.get("provider"));
    a.put("contentId", course.get("contentId"));
    a.put("employeeId", p.learnovaCode());
    a.put("title", course.get("title"));
    a.put("mandatory", mandatory);
    a.put("completed", completed);
    a.put("dueDate", due);
    a.put("source", source);
    return a;
  }

  /** §5.7 completion evidence: a recorded completion on or before the reference date. */
  private boolean completed(long personId, String courseId, LocalDate ref) {
    Integer n = jdbc.queryForObject("""
        SELECT COUNT(*) FROM learning_activity WHERE person_id = ? AND course_id = ?
          AND completed = TRUE AND completed_at IS NOT NULL AND completed_at < ?
        """, Integer.class, personId, courseId, java.sql.Timestamp.valueOf(ref.plusDays(1).atStartOfDay()));
    return n != null && n > 0;
  }

  /** §5.9 progress: completed mandatory modules / mandatory modules, each module once. */
  private List<Map<String, Object>> paths(PersonRow p, Courses courses, LocalDate ref) {
    List<Map<String, Object>> out = new ArrayList<>();
    var assigned = jdbc.queryForList("""
        SELECT a.path_id, a.source_file, a.source_row, a.path_assignment_id, l.name
        FROM path_assignment a LEFT JOIN learning_path l ON l.path_id = a.path_id
        WHERE a.person_id = ? ORDER BY a.path_assignment_id
        """, p.id());
    for (var a : assigned) {
      String pathId = (String) a.get("path_id");
      List<Map<String, Object>> modules = new ArrayList<>();
      int[] counts = new int[2];
      jdbc.query("""
          SELECT module_id, course_id, mandatory, sequence, source_file, source_row
          FROM path_module WHERE path_id = ? ORDER BY sequence, module_id
          """, (RowCallbackHandler) rs -> {
            String courseId = rs.getString(2);
            Map<String, Object> course = courses.byId().get(courseId);
            boolean mandatory = rs.getBoolean(3);
            boolean done = completed(p.id(), courseId, ref);
            if (mandatory) {
              counts[1]++;
              if (done) counts[0]++;
            }
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("provider", course == null ? "Unknown" : course.get("provider"));
            m.put("contentId", course == null ? courseId : course.get("contentId"));
            m.put("position", rs.getObject(4) == null ? modules.size() + 1 : rs.getInt(4));
            m.put("title", course == null ? rs.getString(1) : course.get("title"));
            m.put("mandatory", mandatory);
            m.put("completed", done);
            m.put("courseActive", course != null && Boolean.TRUE.equals(course.get("active")));
            m.put("durationHours", course == null ? null : course.get("durationHours"));
            m.put("source", new Source(rs.getString(5) == null ? "path_module" : rs.getString(5),
                (Integer) rs.getObject(6), pathId + ":" + rs.getString(1), "LEARNING_PATH", null));
            modules.add(m);
          }, pathId);
      Map<String, Object> path = new LinkedHashMap<>();
      path.put("employeeId", p.learnovaCode());
      path.put("pathId", pathId);
      path.put("title", a.get("name") == null ? pathId : a.get("name"));
      path.put("completedMandatory", counts[0]);
      path.put("totalMandatory", counts[1]);
      path.put("progressPercent", counts[1] == 0 ? null : 100.0 * counts[0] / counts[1]);
      path.put("modules", modules);
      path.put("source", new Source((String) a.get("source_file"), (Integer) a.get("source_row"),
          (String) a.get("path_assignment_id"), "LEARNING_PATH_ASSIGNMENT", null));
      out.add(path);
    }
    return out;
  }

  /**
   * Certifications of the person. Validated ones are VALID, EXPIRING (inside the warning window)
   * or EXPIRED on the reference date; others are UNRESOLVED. Only validated, role-relevant ones
   * are mandatory.
   */
  private List<Map<String, Object>> certifications(PersonRow p) {
    var rows = jdbc.queryForList("""
        SELECT certification_id, name, expiration_date, validation_state, role_relevant, replaces_id,
          source_file, source_row
        FROM certification WHERE person_id = ? ORDER BY certification_id
        """, p.id());
    Map<String, String> replacedBy = new HashMap<>();
    for (var r : rows) {
      if ("Validated".equals(r.get("validation_state")) && r.get("replaces_id") != null) {
        replacedBy.put((String) r.get("replaces_id"), (String) r.get("certification_id"));
      }
    }
    List<Map<String, Object>> out = new ArrayList<>();
    for (var r : rows) {
      boolean validated = "Validated".equals(r.get("validation_state"));
      boolean relevant = Boolean.TRUE.equals(r.get("role_relevant"));
      java.sql.Date expires = (java.sql.Date) r.get("expiration_date");
      LocalDate expiry = expires == null ? null : expires.toLocalDate();
      String state = "UNRESOLVED";
      if (validated) {
        ComplianceStatus cs = evaluator.certificationCompliance(true, true, expiry);
        state = cs == ComplianceStatus.Compliant ? "VALID"
            : cs == ComplianceStatus.AtRisk ? "EXPIRING" : "EXPIRED";
      }
      String id = (String) r.get("certification_id");
      Map<String, Object> c = new LinkedHashMap<>();
      c.put("employeeId", p.learnovaCode());
      c.put("certificationId", id);
      c.put("name", r.get("name"));
      c.put("mandatory", validated && relevant);
      c.put("state", state);
      c.put("expiresOn", expiry);
      c.put("supersededBy", replacedBy.get(id));
      c.put("renewalCourseId", null);
      c.put("source", new Source(r.get("source_file") == null ? "certification" : (String) r.get("source_file"),
          (Integer) r.get("source_row"), id, "CERTIFICATION", null));
      out.add(c);
    }
    return out;
  }

  /** Entitlement per catalogue provider; without a fixture it is UNKNOWN (§5.14). */
  private List<Map<String, Object>> access(PersonRow p, Courses courses) {
    Map<String, Map<String, Object>> byProvider = new LinkedHashMap<>();
    courses.list().forEach(c -> byProvider.putIfAbsent(((String) c.get("provider")).toLowerCase(), null));
    for (var r : jdbc.queryForList("""
        SELECT access_id, provider, state, source_file, source_row FROM platform_access
        WHERE person_id = ? ORDER BY access_id
        """, p.id())) {
      String key = ((String) r.get("provider")).toLowerCase();
      if (byProvider.get(key) != null) continue;
      Map<String, Object> a = new LinkedHashMap<>();
      a.put("employeeId", p.learnovaCode());
      a.put("provider", r.get("provider"));
      a.put("status", "Active".equalsIgnoreCase((String) r.get("state")) ? "ACTIVE" : "INACTIVE");
      a.put("source", new Source((String) r.get("source_file"), (Integer) r.get("source_row"),
          (String) r.get("access_id"), "PLATFORM_ACCESS", null));
      byProvider.put(key, a);
    }
    List<Map<String, Object>> out = new ArrayList<>();
    Map<String, String> names = new HashMap<>();
    courses.list().forEach(c -> names.putIfAbsent(((String) c.get("provider")).toLowerCase(), (String) c.get("provider")));
    byProvider.forEach((key, a) -> {
      if (a != null) {
        out.add(a);
      } else {
        Map<String, Object> unknown = new LinkedHashMap<>();
        unknown.put("employeeId", p.learnovaCode());
        unknown.put("provider", names.getOrDefault(key, key));
        unknown.put("status", "UNKNOWN");
        unknown.put("source", null);
        out.add(unknown);
      }
    });
    return out;
  }
}
