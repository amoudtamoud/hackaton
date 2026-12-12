package com.learnova.hub.approval;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.learnova.hub.security.JwtService;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.Session;
import com.learnova.hub.snapshot.InitializationService;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;
import java.util.stream.StreamSupport;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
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

/** Training requests from the employee to the final decision, called as each role on real data. */
@SpringBootTest
@AutoConfigureMockMvc
@EnabledIfEnvironmentVariable(named = "IT_DB_URL", matches = "jdbc:postgresql:.*")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class TrainingRequestWorkflowTest {
  private static final String EMPLOYEE = "adriana.esteves.00279@example.invalid";
  private static final String MANAGER = "adriana.ramos.01875@example.invalid";
  private static final String TRAINING = "pedro.almeida.luar.00030@example.invalid";

  @DynamicPropertySource
  static void database(DynamicPropertyRegistry registry) throws IOException {
    registry.add("spring.datasource.url", () -> System.getenv("IT_DB_URL"));
    registry.add("spring.datasource.username", () -> System.getenv("IT_DB_USER"));
    registry.add("spring.datasource.password", () -> System.getenv("IT_DB_PASSWORD"));
    registry.add("learnova.data.input-dir", () -> System.getenv().getOrDefault("IT_INPUT_DIR", "/data/input"));
    String output = Files.createTempDirectory("workflow-it").toString();
    registry.add("learnova.data.output-dir", () -> output);
  }

  @Autowired MockMvc mvc;
  @Autowired JwtService jwt;
  @Autowired InitializationService initialization;
  @Autowired JdbcTemplate jdbc;
  private final ObjectMapper json = new ObjectMapper();
  private final List<String> created = new ArrayList<>();

  @BeforeAll
  void initialize() throws IOException {
    initialization.initialize();
  }

  @AfterEach
  void removeCreatedRequests() {
    for (String id : created) {
      jdbc.update("DELETE FROM approval_decision WHERE request_id = ?", id);
      jdbc.update("DELETE FROM training_request WHERE request_id = ?", id);
    }
    created.clear();
  }

  private JsonNode read(String path, String email, Role role, int expected) throws Exception {
    return body(mvc.perform(get(path).header("Authorization", token(email, role)))
        .andExpect(status().is(expected)).andReturn().getResponse().getContentAsByteArray());
  }

  private JsonNode send(String path, Object content, String email, Role role, int expected) throws Exception {
    return body(mvc.perform(post(path).header("Authorization", token(email, role))
            .contentType(MediaType.APPLICATION_JSON).content(json.writeValueAsString(content)))
        .andExpect(status().is(expected)).andReturn().getResponse().getContentAsByteArray());
  }

  private JsonNode body(byte[] content) throws IOException {
    return content.length == 0 ? null : json.readTree(new String(content, StandardCharsets.UTF_8));
  }

  private String token(String email, Role role) {
    return "Bearer " + jwt.issue(new Session(email, role, "demo"));
  }

  private String request() throws Exception {
    String course = jdbc.queryForList("""
        SELECT course_id FROM course WHERE active AND course_id NOT IN
          (SELECT course_id FROM training_request WHERE course_id IS NOT NULL) ORDER BY course_id
        """, String.class).get(created.size());
    JsonNode answer = send("/api/training-requests", Map.of("courseId", course), EMPLOYEE, Role.Employee, 200);
    assertThat(answer.get("status").asText()).isEqualTo("Pending Manager Approval");
    created.add(answer.get("requestId").asText());
    return answer.get("requestId").asText();
  }

  private JsonNode decide(String id, boolean approve, String comment, String email, Role role, int expected)
      throws Exception {
    Map<String, Object> decision = new HashMap<>();
    decision.put("requestId", id);
    decision.put("approve", approve);
    decision.put("reason", comment);
    return send("/api/approvals/decide", decision, email, role, expected);
  }

  private static JsonNode find(JsonNode list, String id) {
    return StreamSupport.stream(list.spliterator(), false)
        .filter(n -> n.get("requestId").asText().equals(id)).findFirst().orElse(null);
  }

  private String state(String id) {
    return jdbc.queryForObject("SELECT state FROM training_request WHERE request_id = ?", String.class, id);
  }

  private List<String> notified(String id, String recipient) {
    return jdbc.queryForList("SELECT kind FROM notification WHERE event_key LIKE ? AND recipient = ? ORDER BY id",
        String.class, id + ":%", recipient);
  }

  @Test
  void approvedByBothRolesThenShownToFinance() throws Exception {
    String id = request();
    assertThat(notified(id, MANAGER)).containsExactly("approval_step");
    JsonNode waiting = find(read("/api/approvals", MANAGER, Role.Manager, 200), id);
    assertThat(waiting.get("canDecide").asBoolean()).isTrue();
    assertThat(waiting.get("employeeName").asText()).isEqualTo("Adriana Esteves");
    // The Training Manager sees it only after the manager's approval, Finance only at the end.
    assertThat(find(read("/api/approvals", TRAINING, Role.Training, 200), id)).isNull();
    decide(id, true, null, TRAINING, Role.Training, 409);
    assertThat(find(read("/api/training-requests/decided", TRAINING, Role.Finance, 200), id)).isNull();

    assertThat(decide(id, true, "  Useful for the team ", MANAGER, Role.Manager, 200).get("status").asText())
        .isEqualTo("Pending Training Manager Approval");
    assertThat(state(id)).isEqualTo("Pending");
    decide(id, true, null, MANAGER, Role.Manager, 409);
    JsonNode forTraining = find(read("/api/approvals", TRAINING, Role.Training, 200), id);
    assertThat(forTraining.get("canDecide").asBoolean()).isTrue();
    assertThat(forTraining.get("decisions").get(0).get("comment").asText()).isEqualTo("Useful for the team");
    assertThat(find(read("/api/approvals", MANAGER, Role.Manager, 200), id).get("canDecide").asBoolean()).isFalse();

    assertThat(decide(id, true, null, TRAINING, Role.Training, 200).get("status").asText()).isEqualTo("Approved");
    assertThat(state(id)).isEqualTo("Approved");
    JsonNode finance = find(read("/api/training-requests/decided", TRAINING, Role.Finance, 200), id);
    assertThat(finance.get("outcome").asText()).isEqualTo("Accepted");
    assertThat(finance.get("decidedBy").asText()).isEqualTo("Pedro Almeida Luar");
    assertThat(finance.get("decidedByRole").asText()).isEqualTo("Training Manager");
    assertThat(finance.has("justification")).isFalse();
    assertThat(notified(id, EMPLOYEE)).containsExactly("approval_progress", "approved");
  }

  @Test
  void aRejectionStopsTheWorkflow() throws Exception {
    String first = request(), second = request();
    assertThat(decide(first, false, "Not this year", MANAGER, Role.Manager, 200).get("status").asText())
        .isEqualTo("Rejected by Manager");
    assertThat(state(first)).isEqualTo("Rejected");
    decide(first, true, null, TRAINING, Role.Training, 409);
    assertThat(find(read("/api/approvals", TRAINING, Role.Training, 200), first)).isNull();

    decide(second, true, null, MANAGER, Role.Manager, 200);
    assertThat(decide(second, false, null, TRAINING, Role.Training, 200).get("status").asText())
        .isEqualTo("Rejected by Training Manager");

    JsonNode finance = read("/api/training-requests/decided", TRAINING, Role.Finance, 200);
    assertThat(find(finance, first).get("outcome").asText()).isEqualTo("Rejected");
    assertThat(find(finance, first).get("decidedBy").asText()).isEqualTo("Adriana Ramos");
    assertThat(find(finance, second).get("decidedByRole").asText()).isEqualTo("Training Manager");
    JsonNode mine = find(read("/api/training-requests/mine", EMPLOYEE, Role.Employee, 200), first);
    assertThat(mine.get("decisions").get(0).get("comment").asText()).isEqualTo("Not this year");
  }

  @Test
  void eachRoleReachesOnlyItsOwnPart() throws Exception {
    String id = request();
    decide(id, true, null, EMPLOYEE, Role.Employee, 403);
    decide(id, true, null, TRAINING, Role.Finance, 403);
    decide("REQ-UNKNOWN", true, null, MANAGER, Role.Manager, 404);
    decide(id, true, "x".repeat(1001), MANAGER, Role.Manager, 400);
    // A request of someone outside the manager's team is neither listed nor decided.
    String outside = jdbc.queryForObject("""
        SELECT r.request_id FROM training_request r JOIN person p ON p.id = r.person_id
        WHERE r.state = 'Pending' AND p.manager_email <> ? ORDER BY r.request_id LIMIT 1
        """, String.class, MANAGER);
    assertThat(find(read("/api/approvals", MANAGER, Role.Manager, 200), outside)).isNull();
    decide(outside, true, null, MANAGER, Role.Manager, 403);

    read("/api/approvals", EMPLOYEE, Role.Employee, 403);
    read("/api/approvals", TRAINING, Role.Finance, 403);
    read("/api/training-requests/decided", MANAGER, Role.Manager, 403);
    read("/api/training-requests/decided", EMPLOYEE, Role.Employee, 403);
    send("/api/training-requests", Map.of("courseId", "C00001"), MANAGER, Role.Manager, 403);
  }

  @Test
  void aStepIsDecidedOnce() throws Exception {
    String id = request();
    Callable<Integer> approve = () -> mvc.perform(post("/api/approvals/decide")
            .header("Authorization", token(MANAGER, Role.Manager)).contentType(MediaType.APPLICATION_JSON)
            .content("{\"requestId\":\"" + id + "\",\"approve\":true}"))
        .andReturn().getResponse().getStatus();
    var pool = Executors.newFixedThreadPool(4);
    List<Integer> results = new ArrayList<>();
    for (var f : pool.invokeAll(List.of(approve, approve, approve, approve))) results.add(f.get());
    pool.shutdown();
    assertThat(results).containsExactlyInAnyOrder(200, 409, 409, 409);
  }

  @Test
  void importedDecisionsNameTheRoleOnly() throws Exception {
    JsonNode finance = read("/api/training-requests/decided", TRAINING, Role.Finance, 200);
    assertThat(finance.size()).isEqualTo(60);
    int accepted = 0;
    for (JsonNode n : finance) {
      if ("Accepted".equals(n.get("outcome").asText())) accepted++;
      assertThat(n.get("decidedBy").isNull()).isTrue();
      assertThat(n.get("decidedByRole").asText()).isNotBlank();
    }
    assertThat(accepted).isEqualTo(40);
  }
}
