package com.learnova.hub.agent;

import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.population.PersonRow;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Who the bearer of a session is, for the AI service: identity and role come from the signed
 * session, never from a question or a header. The AI service refuses Finance itself, and every
 * agent endpoint refuses it again.
 */
@RestController
@RequestMapping("/api/agent")
public class AgentContextController {
  private final ScopeService scope;
  private final ReferenceDateProvider refs;

  public AgentContextController(ScopeService scope, ReferenceDateProvider refs) {
    this.scope = scope;
    this.refs = refs;
  }

  @GetMapping("/context")
  public AgentContract.Context context() {
    Session session = scope.currentSession();
    PersonRow person = scope.currentPerson();
    return new AgentContract.Context(person.learnovaCode(), session.role().name(),
        refs.referenceDate(), Map.of());
  }
}
