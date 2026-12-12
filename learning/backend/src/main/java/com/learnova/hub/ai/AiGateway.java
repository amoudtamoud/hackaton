package com.learnova.hub.ai;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.learnova.hub.event.DomainEventPublisher;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/**
 * Entry point of the AI assistant. With {@code learnova.ai.engine=python} (default) the AI service
 * answers: it plans, runs the specialists over this backend's agent API with the user's own
 * session, and validates its answer. The deterministic engine of this class answers only when
 * the AI service is unavailable (or with {@code engine=fallback}), and says so. Authorization
 * failures are never answered by the fallback, and Finance has no assistant.
 *
 * <p>No database transaction spans the outbound call. The audit keeps operational metadata
 * only: no question, answer, employee record or token.
 */
@Service
public class AiGateway {
  @Value("${learnova.ai.engine:python}") private String engine;

  private final JdbcTemplate jdbc;
  private final ScopeService scope;
  private final ToolRegistry tools;
  private final FallbackIntentEngine fallback;
  private final AnswerVerifier verifier;
  private final PromptSanitizer sanitizer;
  private final DomainEventPublisher events;
  private final PythonAiClient python;
  private final ObjectMapper json = new ObjectMapper();

  public AiGateway(JdbcTemplate jdbc, ScopeService scope, ToolRegistry tools,
                   FallbackIntentEngine fallback, AnswerVerifier verifier,
                   PromptSanitizer sanitizer, DomainEventPublisher events, PythonAiClient python) {
    this.jdbc = jdbc; this.scope = scope; this.tools = tools;
    this.fallback = fallback; this.verifier = verifier; this.sanitizer = sanitizer;
    this.events = events; this.python = python;
  }

  public record ChatBody(String prompt) {}

  /**
   * {@code text}, {@code sources} and {@code refused} keep the original contract. {@code ai}
   * is the AI service's full answer (findings, evidence, actions, agents), null for fallback.
   */
  public record Answer(String text, List<String> sources, boolean refused, String engine,
                       boolean fallback, String fallbackReason, String correlationId, JsonNode ai) {
    public Answer(String text, List<String> sources, boolean refused) {
      this(text, sources, refused, "fallback", true, null, null, null);
    }
  }

  public Answer chat(ChatBody body) {
    return chat(body, null);
  }

  public Answer chat(ChatBody body, String bearerToken) {
    Session s = scope.currentSession();
    String correlationId = UUID.randomUUID().toString();
    if (s.role() == Role.Finance) {
      audit(s, correlationId, Map.of("engine", "none", "status", "FORBIDDEN"), true, false);
      return new Answer("The AI assistant is not available for the Finance role.", List.of(), true,
          "none", false, null, correlationId, null);
    }
    String question = body == null || body.prompt() == null ? "" : body.prompt().trim();
    if (question.isEmpty() || question.length() > 2000) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "the question must have 1 to 2000 characters");
    }
    sanitizer.sanitize(question);
    if (sanitizer.detectedInjection()) {
      audit(s, correlationId, Map.of("engine", "none", "status", "REFUSED"), true, false);
      return new Answer("I can't do that. Please rephrase your question.", List.of(), true,
          "none", false, null, correlationId, null);
    }
    if ("python".equalsIgnoreCase(engine) && bearerToken != null) {
      long started = System.nanoTime();
      try {
        JsonNode ai = python.chat(question, bearerToken, correlationId);
        audit(s, correlationId, metadata(ai, started), "FORBIDDEN".equals(ai.path("overall_status").asText()),
            List.of("PASSED", "CORRECTED", "NOT_APPLICABLE").contains(
                ai.path("metadata").path("validation").path("outcome").asText()));
        return fromPython(ai, correlationId);
      } catch (PythonAiClient.AiServiceException e) {
        if (!e.allowsFallback()) {
          audit(s, correlationId, Map.of("engine", "python", "status", e.failure().name()), true, false);
          HttpStatus status = e.failure() == PythonAiClient.Failure.UNAUTHORIZED ? HttpStatus.UNAUTHORIZED
              : e.failure() == PythonAiClient.Failure.FORBIDDEN ? HttpStatus.FORBIDDEN : HttpStatus.BAD_REQUEST;
          throw new ResponseStatusException(status, "the AI service refused the request");
        }
        return deterministic(s, question, correlationId, e.failure().name());
      }
    }
    return deterministic(s, question, correlationId, "python".equalsIgnoreCase(engine) ? "NO_SESSION_TOKEN" : "ENGINE_FALLBACK");
  }

  /** The original deterministic answer, clearly marked as such. */
  private Answer deterministic(Session s, String question, String correlationId, String reason) {
    Map<String, String> toolOutputs = tools.invokeFor(s, question);
    Answer draft = fallback.answer(s, question, toolOutputs);
    boolean verified = verifier.verify(draft.text(), toolOutputs.values());
    String text = verified ? draft.text() : fallback.safeTemplate(s, question, toolOutputs);
    Map<String, Object> meta = new LinkedHashMap<>();
    meta.put("engine", "fallback");
    meta.put("status", "FALLBACK");
    meta.put("fallbackReason", reason);
    meta.put("tools", new ArrayList<>(toolOutputs.keySet()));
    audit(s, correlationId, meta, false, verified);
    return new Answer(text, List.copyOf(toolOutputs.keySet()), false, "fallback", true, reason,
        correlationId, null);
  }

  private static Answer fromPython(JsonNode ai, String correlationId) {
    List<String> sources = new ArrayList<>();
    ai.path("evidence_references").forEach(e -> sources.add(e.asText()));
    boolean refused = "FORBIDDEN".equals(ai.path("overall_status").asText())
        || "OUT_OF_SCOPE".equals(ai.path("overall_status").asText());
    return new Answer(ai.path("answer").asText(), sources, refused, "python", false, null,
        correlationId, ai);
  }

  /** Operational metadata only. */
  private static Map<String, Object> metadata(JsonNode ai, long started) {
    Map<String, Object> m = new LinkedHashMap<>();
    JsonNode meta = ai.path("metadata");
    m.put("engine", "python");
    m.put("status", ai.path("overall_status").asText());
    List<String> agents = new ArrayList<>();
    ai.path("agents_executed").forEach(a -> agents.add(a.asText()));
    m.put("agents", agents);
    m.put("executionMode", ai.path("execution_mode").asText(null));
    m.put("latencyMs", (System.nanoTime() - started) / 1_000_000);
    m.put("toolCalls", meta.path("tool_calls").asInt());
    m.put("llmCalls", meta.path("llm_calls").asInt());
    m.put("totalTokens", ai.path("token_usage").path("total").path("total_tokens").isNumber()
        ? ai.path("token_usage").path("total").path("total_tokens").asInt() : null);
    m.put("generationMode", meta.path("generation_mode").asText(null));
    m.put("validation", meta.path("validation").path("outcome").asText(null));
    m.put("evidenceMode", meta.path("evidence_mode").asText(null));
    return m;
  }

  private void audit(Session s, String correlationId, Map<String, Object> metadata, boolean refused,
                     boolean verified) {
    try {
      Map<String, Object> details = new LinkedHashMap<>(metadata);
      details.put("correlationId", correlationId);
      jdbc.update("""
          INSERT INTO ai_interaction(actor, actor_role, prompt, tools_called, response_text, refused, verified)
          VALUES(?,?,?,?,?,?,?)
          """, s.email(), s.role().name(), null, json.writeValueAsString(details), null, refused, verified);
      events.publish("ai.answered", "ai_interaction", correlationId, null,
          Map.of("role", s.role().name(), "engine", String.valueOf(metadata.get("engine")),
              "status", String.valueOf(metadata.get("status"))),
          s.email(), s.role().name());
    } catch (Exception ignored) { /* logging must not break the chat */ }
  }
}
