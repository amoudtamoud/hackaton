package com.learnova.hub.integrity;

import com.fasterxml.jackson.databind.JsonNode;
import com.learnova.hub.ai.AnswerVerifier;
import com.learnova.hub.ai.PythonAiClient;
import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.event.DomainEventPublisher;
import com.learnova.hub.integrity.IntegrityService.CaseDetail;
import com.learnova.hub.integrity.IntegrityService.Flag;
import java.sql.Date;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/**
 * Asks the AI service to triage one person's flags for the reviewer: a risk level, a summary,
 * innocent explanations to rule out and questions to ask. The AI decides nothing: flags and their
 * figures come from {@link IntegrityRules}, and every number the AI writes must appear in that
 * evidence, or its text is replaced by the deterministic one. When the AI is unavailable the
 * deterministic text is used and marked as such, without a risk level.
 */
@Service
public class IntegrityTriageService {
  static final Set<String> RISK_LEVELS = Set.of("LOW", "MEDIUM", "HIGH");

  @Value("${learnova.ai.engine:python}") private String engine;

  private final IntegrityService integrity;
  private final PythonAiClient python;
  private final AnswerVerifier verifier;
  private final JdbcTemplate jdbc;
  private final DomainEventPublisher events;
  private final ReferenceDateProvider refs;

  public IntegrityTriageService(IntegrityService integrity, PythonAiClient python,
                                AnswerVerifier verifier, JdbcTemplate jdbc,
                                DomainEventPublisher events, ReferenceDateProvider refs) {
    this.integrity = integrity; this.python = python; this.verifier = verifier;
    this.jdbc = jdbc; this.events = events; this.refs = refs;
  }

  record Result(String engine, String fallbackReason, String riskLevel, String summary,
                List<String> benign, List<String> questions, String model) {}

  public CaseDetail triage(String employeeId, String bearerToken, String actor, String role) {
    CaseDetail c = integrity.caseOf(employeeId);
    List<Flag> flags = c.flags().stream().filter(Flag::stillDetected).toList();
    if (flags.isEmpty()) {
      throw new ResponseStatusException(HttpStatus.CONFLICT, "the latest scan found no flag for this employee");
    }
    Map<String, Object> caseFile = caseFile(c, flags);
    String evidenceText = integrity.write(caseFile);
    String correlationId = UUID.randomUUID().toString();
    long started = System.nanoTime();

    Result result;
    if (!"python".equalsIgnoreCase(engine)) {
      result = fallback(flags, "ENGINE_FALLBACK");
    } else if (bearerToken == null) {
      result = fallback(flags, "NO_SESSION_TOKEN");
    } else {
      try {
        result = fromAi(python.triage(caseFile, bearerToken, correlationId), flags, evidenceText);
      } catch (PythonAiClient.AiServiceException e) {
        if (!e.allowsFallback()) {
          audit(actor, role, correlationId, "python", e.failure().name(), started);
          throw new ResponseStatusException(
              e.failure() == PythonAiClient.Failure.UNAUTHORIZED ? HttpStatus.UNAUTHORIZED
                  : e.failure() == PythonAiClient.Failure.FORBIDDEN ? HttpStatus.FORBIDDEN
                  : HttpStatus.BAD_REQUEST, "the AI service refused the request");
        }
        result = fallback(flags, e.failure().name());
      }
    }
    store(c.person().id(), IntegrityService.flagIds(flags), result, actor);
    audit(actor, role, correlationId, result.engine(),
        result.fallbackReason() == null ? "OK" : result.fallbackReason(), started);
    return integrity.caseOf(employeeId);
  }

  /** What the AI sees: the person's role, the flags with their evidence, and a baseline. */
  Map<String, Object> caseFile(CaseDetail c, List<Flag> flags) {
    Map<String, Object> employee = new LinkedHashMap<>();
    employee.put("employeeId", c.person().employeeId());
    employee.put("businessUnit", c.person().businessUnit());
    employee.put("jobTitle", c.person().jobTitle());
    Map<String, Object> baseline = new LinkedHashMap<>();
    var ref = refs.referenceDate();
    baseline.put("completionsLast365Days", jdbc.queryForObject("""
        SELECT COUNT(*) FROM learning_activity WHERE person_id = ? AND completed_at IS NOT NULL
          AND CAST(completed_at AS DATE) > ? AND CAST(completed_at AS DATE) <= ?
        """, Long.class, c.person().id(), Date.valueOf(ref.minusDays(365)), Date.valueOf(ref)));
    baseline.put("completionsTotal", jdbc.queryForObject("""
        SELECT COUNT(*) FROM learning_activity WHERE person_id = ? AND completed_at IS NOT NULL
          AND CAST(completed_at AS DATE) <= ?
        """, Long.class, c.person().id(), Date.valueOf(ref)));
    List<Map<String, Object>> items = new ArrayList<>();
    for (Flag f : flags) {
      Map<String, Object> m = new LinkedHashMap<>();
      m.put("flagId", f.id());
      m.put("rule", f.rule());
      m.put("date", f.date());
      m.put("reviewStatus", f.status());
      m.put("summary", f.summary());
      m.put("evidence", f.evidence());
      items.add(m);
    }
    Map<String, Object> file = new LinkedHashMap<>();
    file.put("referenceDate", ref.toString());
    file.put("employee", employee);
    file.put("baseline", baseline);
    file.put("thresholds", integrity.thresholds());
    file.put("flags", items);
    return file;
  }

  Result fromAi(JsonNode ai, List<Flag> flags, String evidenceText) {
    String risk = ai.path("risk_level").asText("");
    if (!RISK_LEVELS.contains(risk)) return fallback(flags, "INVALID_RESPONSE");
    String summary = ai.path("summary").asText("").trim();
    List<String> benign = strings(ai.path("benign_explanations"));
    List<String> questions = strings(ai.path("reviewer_questions"));
    if (summary.isEmpty() || summary.length() > 2000) return fallback(flags, "INVALID_RESPONSE");
    List<String> texts = new ArrayList<>(benign);
    texts.addAll(questions);
    texts.add(summary);
    for (String t : texts) {
      // Every figure the AI writes must come from the evidence it was given.
      if (!verifier.verify(t, List.of(evidenceText))) return fallback(flags, "UNVERIFIED_NUMBERS");
    }
    return new Result("AI", null, risk, summary, benign, questions, ai.path("model").asText(null));
  }

  /** The deterministic text: the flags' own sentences and standard checks for each rule. */
  static Result fallback(List<Flag> flags, String reason) {
    Set<String> rules = new LinkedHashSet<>();
    flags.forEach(f -> rules.add(f.rule()));
    StringBuilder summary = new StringBuilder();
    for (Flag f : flags) summary.append(summary.isEmpty() ? "" : " ").append(f.summary());
    List<String> benign = new ArrayList<>(), questions = new ArrayList<>();
    for (String r : rules) {
      switch (r) {
        case IntegrityRules.BURST -> {
          benign.add("The completions may have been imported in bulk or synchronized late by the provider.");
          questions.add("Were these completions recorded by the employee, or imported in bulk?");
        }
        case IntegrityRules.TOO_FAST -> {
          benign.add("The employee may already have known the material, or followed it outside the platform.");
          questions.add("Did the employee pass an assessment for this course?");
        }
        case IntegrityRules.NO_ACTIVITY -> {
          benign.add("The provider may have recorded attendance without tracking time.");
          questions.add("Is there an attendance sheet or certificate for this completion?");
        }
        case IntegrityRules.DAY_OVERLOAD -> {
          benign.add("Courses followed over several days may all have been marked complete on the same day.");
          questions.add("When did the employee actually follow these courses?");
        }
        default -> { }
      }
    }
    return new Result("FALLBACK", reason, null, summary.toString(), benign, questions, null);
  }

  private void store(long personId, String flagIds, Result r, String actor) {
    jdbc.update("DELETE FROM integrity_triage WHERE person_id = ?", personId);
    jdbc.update("""
        INSERT INTO integrity_triage(person_id, flag_ids, engine, fallback_reason, risk_level, summary,
                                     benign_explanations, reviewer_questions, model, created_by)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """, personId, flagIds, r.engine(), r.fallbackReason(), r.riskLevel(), r.summary(),
        integrity.write(r.benign()), integrity.write(r.questions()), r.model(), actor);
  }

  /** Operational metadata only, as for the assistant: no evidence, prompt or answer. */
  private void audit(String actor, String role, String correlationId, String engineName,
                     String status, long started) {
    try {
      Map<String, Object> meta = new LinkedHashMap<>();
      meta.put("feature", "integrity-triage");
      meta.put("engine", engineName);
      meta.put("status", status);
      meta.put("latencyMs", (System.nanoTime() - started) / 1_000_000);
      meta.put("correlationId", correlationId);
      jdbc.update("""
          INSERT INTO ai_interaction(actor, actor_role, prompt, tools_called, response_text, refused, verified)
          VALUES(?,?,?,?,?,?,?)
          """, actor, role, null, integrity.write(meta), null, false, "AI".equals(engineName));
      events.publish("integrity.triaged", "ai_interaction", correlationId, null,
          Map.of("engine", engineName, "status", status), actor, role);
    } catch (Exception ignored) { /* logging must not break the triage */ }
  }

  private static List<String> strings(JsonNode array) {
    List<String> out = new ArrayList<>();
    if (array == null || !array.isArray()) return out;
    for (JsonNode n : array) {
      String s = n.asText("").trim();
      if (!s.isEmpty() && s.length() <= 500 && out.size() < 3) out.add(s);
    }
    return out;
  }
}
