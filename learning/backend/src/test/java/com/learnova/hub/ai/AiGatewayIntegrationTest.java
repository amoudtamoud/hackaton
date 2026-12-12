package com.learnova.hub.ai;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.learnova.hub.security.JwtService;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.Session;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;

/**
 * The AI gateway against a stand-in for the AI service, over real HTTP. Needs the isolated
 * database (IT_DB_URL) for the application context; no model is called.
 */
@SpringBootTest
@AutoConfigureMockMvc
@EnabledIfEnvironmentVariable(named = "IT_DB_URL", matches = "jdbc:postgresql:.*")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class AiGatewayIntegrationTest {
  private static final AtomicReference<String> MODE = new AtomicReference<>("ok");
  private static final List<Map<String, String>> SEEN = new CopyOnWriteArrayList<>();
  private static HttpServer server;

  private static final String ANSWER = """
      {"request_id":"r1","answer":"Your team's employee compliance rate is 3.64%%.",
       "executive_summary":null,"key_findings":[{"statement":"Rate","severity":null,
       "finding_ids":["F1"],"evidence_references":["compliance-calculation"]}],
       "recommended_actions":[],"evidence_references":["compliance-calculation"],
       "data_limitations":[],"suggested_questions":[],"agents_executed":["COMPLIANCE_AGENT"],
       "execution_mode":"SINGLE","overall_status":"%s","reference_date":"2026-12-10",
       "mock_mode":false,"token_usage":{"planning":{"llm_calls":1},"synthesis":{"llm_calls":0},
       "total":{"llm_calls":1,"total_tokens":120}},"execution_duration_ms":10,
       "metadata":{"language":"en","generation_mode":"DETERMINISTIC_FALLBACK",
       "fallback_reason":"SIMPLE_ANSWER","evidence_mode":"REAL","llm_calls":1,"tool_calls":1,
       "latency":{},"validation":{"outcome":"NOT_APPLICABLE"}},
       "evidence":[{"evidence_id":"compliance-calculation","source_file":"compliance-calculation",
       "source_row":null,"record_id":"employee-rate","evidence_type":"CALCULATION","mock_mode":false}],
       "agent_runs":[{"task_id":"t1","agent":"COMPLIANCE_AGENT","status":"SUCCESS","depends_on":[],
       "duration_ms":5,"tools":[{"name":"get_compliance_status","succeeded":true}],"evidence_count":1}],
       "routing_corrections":[]}
      """;

  @DynamicPropertySource
  static void properties(DynamicPropertyRegistry registry) throws IOException {
    server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext("/", exchange -> {
      SEEN.add(Map.of("path", exchange.getRequestURI().getPath(),
          "authorization", String.valueOf(exchange.getRequestHeaders().getFirst("Authorization")),
          "correlation", String.valueOf(exchange.getRequestHeaders().getFirst("X-Correlation-Id")),
          "body", new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8)));
      String mode = MODE.get();
      int status = 200;
      String body;
      switch (mode) {
        case "slow" -> {
          try { Thread.sleep(4000); } catch (InterruptedException ignored) { }
          body = ANSWER.formatted("SUCCESS");
        }
        case "invalid" -> body = "{\"unexpected\":true}";
        case "partial" -> body = ANSWER.formatted("PARTIAL");
        case "401" -> { status = 401; body = "{}"; }
        case "403" -> { status = 403; body = "{}"; }
        case "503" -> { status = 503; body = "{}"; }
        default -> body = ANSWER.formatted("SUCCESS");
      }
      byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
      exchange.getResponseHeaders().add("Content-Type", "application/json");
      exchange.sendResponseHeaders(status, bytes.length);
      exchange.getResponseBody().write(bytes);
      exchange.close();
    });
    server.start();
    registry.add("spring.datasource.url", () -> System.getenv("IT_DB_URL"));
    registry.add("spring.datasource.username", () -> System.getenv().getOrDefault("IT_DB_USER", "it"));
    registry.add("spring.datasource.password", () -> System.getenv().getOrDefault("IT_DB_PASSWORD", ""));
    registry.add("learnova.ai.service-url", () -> "http://127.0.0.1:" + server.getAddress().getPort());
    registry.add("learnova.ai.timeout-seconds", () -> "2");
    registry.add("learnova.ai.engine", () -> "python");
  }

  @AfterAll
  void stop() {
    server.stop(0);
  }

  @Autowired MockMvc mvc;
  @Autowired JwtService jwt;
  @Autowired JdbcTemplate jdbc;
  private final ObjectMapper json = new ObjectMapper();

  @BeforeEach
  void reset() {
    MODE.set("ok");
    SEEN.clear();
  }

  private String sentToken;

  private String token(Role role) {
    return "Bearer " + jwt.issue(new Session("adriana.ramos.01875@example.invalid", role, "demo"));
  }

  private JsonNode ask(Role role, String question, int expected) throws Exception {
    sentToken = token(role);   // issued once: two tokens differ when issued in different seconds
    var result = mvc.perform(post("/api/ai/chat").header("Authorization", sentToken)
            .contentType(MediaType.APPLICATION_JSON)
            .content(json.writeValueAsString(Map.of("prompt", question))))
        .andExpect(status().is(expected)).andReturn();
    String body = result.getResponse().getContentAsString(StandardCharsets.UTF_8);
    return body.isBlank() ? null : json.readTree(body);
  }

  @Test
  void delegatesToTheAiServiceWithTheSession() throws Exception {
    JsonNode answer = ask(Role.Manager, "What is my team's compliance rate?", 200);
    assertThat(answer.get("engine").asText()).isEqualTo("python");
    assertThat(answer.get("fallback").asBoolean()).isFalse();
    assertThat(answer.get("text").asText()).contains("3.64%");
    assertThat(answer.get("sources").get(0).asText()).isEqualTo("compliance-calculation");
    // Evidence, agents and their tools reach the client unchanged.
    assertThat(answer.get("ai").get("evidence").get(0).get("record_id").asText()).isEqualTo("employee-rate");
    assertThat(answer.get("ai").get("agent_runs").get(0).get("agent").asText()).isEqualTo("COMPLIANCE_AGENT");
    var request = SEEN.get(0);
    // Only the AI service's chat endpoint is called: nothing can loop back to this gateway.
    assertThat(request.get("path")).isEqualTo("/api/ai/chat");
    assertThat(request.get("authorization")).isEqualTo(sentToken);
    assertThat(request.get("correlation")).isEqualTo(answer.get("correlationId").asText());
    assertThat(json.readTree(request.get("body")).get("question").asText())
        .isEqualTo("What is my team's compliance rate?");
  }

  @Test
  void financeHasNoAssistantAndNoCallIsMade() throws Exception {
    JsonNode answer = ask(Role.Finance, "What is the company compliance rate?", 200);
    assertThat(answer.get("refused").asBoolean()).isTrue();
    assertThat(SEEN).isEmpty();
  }

  @Test
  void availabilityFailuresUseTheMarkedFallback() throws Exception {
    for (String mode : List.of("slow", "invalid", "503")) {
      MODE.set(mode);
      JsonNode answer = ask(Role.Manager, "What is my team's compliance rate?", 200);
      assertThat(answer.get("engine").asText()).as(mode).isEqualTo("fallback");
      assertThat(answer.get("fallback").asBoolean()).as(mode).isTrue();
      assertThat(answer.get("fallbackReason").asText()).as(mode).isNotBlank();
      assertThat(answer.get("ai").isNull()).as(mode).isTrue();
    }
  }

  @Test
  void authorizationFailuresAreNeverAnsweredByTheFallback() throws Exception {
    MODE.set("401");
    ask(Role.Manager, "What is my team's compliance rate?", 401);
    MODE.set("403");
    ask(Role.Manager, "What is my team's compliance rate?", 403);
  }

  @Test
  void partialAnswersArePassedOnAsPartial() throws Exception {
    MODE.set("partial");
    JsonNode answer = ask(Role.Manager, "What is my team's compliance rate?", 200);
    assertThat(answer.get("ai").get("overall_status").asText()).isEqualTo("PARTIAL");
    assertThat(answer.get("fallback").asBoolean()).isFalse();
  }

  @Test
  void theAuditKeepsMetadataOnly() throws Exception {
    String question = "Is employee K999999 overdue on a secret course?";
    JsonNode answer = ask(Role.Manager, question, 200);
    var rows = jdbc.queryForList(
        "SELECT prompt, response_text, tools_called::text AS meta FROM ai_interaction"
            + " WHERE tools_called->>'correlationId' = ?", answer.get("correlationId").asText());
    assertThat(rows).hasSize(1);
    assertThat(rows.get(0).get("prompt")).isNull();
    assertThat(rows.get(0).get("response_text")).isNull();
    String meta = (String) rows.get(0).get("meta");
    assertThat(meta).contains("COMPLIANCE_AGENT").contains("\"llmCalls\": 1")
        .doesNotContain("K999999").doesNotContain("Bearer");
  }

  @Test
  void dashboardExplanationsUseTheAiServiceWithSafeFilters() throws Exception {
    mvc.perform(post("/api/ai/explain-kpis").header("Authorization", token(Role.Training))
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"bu\":\"CACIB\",\"from\":\"2026-01-01\",\"to\":\"2026-12-10\",\"x\":\"<script>\"}"))
        .andExpect(status().isOk());
    String question = json.readTree(SEEN.get(0).get("body")).get("question").asText();
    assertThat(question).contains("CACIB").contains("2026-01-01").doesNotContain("<script>");
  }
}
