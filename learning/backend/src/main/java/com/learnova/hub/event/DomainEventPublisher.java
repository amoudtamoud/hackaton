package com.learnova.hub.event;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.context.ApplicationEventPublisher;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * Publishes domain events to Spring's bus and appends them to <code>audit_event</code>.
 * §5.13: audit is append-only; never deleted nor rewritten.
 */
@Component
public class DomainEventPublisher {

  private final JdbcTemplate jdbc;
  private final ApplicationEventPublisher spring;
  private final ObjectMapper json = new ObjectMapper();

  public DomainEventPublisher(JdbcTemplate jdbc, ApplicationEventPublisher spring) {
    this.jdbc = jdbc;
    this.spring = spring;
  }

  public void publish(String type, String entity, String entityId, Map<String,?> before, Map<String,?> after, String actor, String role) {
    jdbc.update(
        "INSERT INTO audit_event(actor,actor_role,event_type,entity,entity_id,before_,after_) VALUES(?,?,?,?,?,?,?)",
        actor, role, type, entity, entityId, writeJson(before), writeJson(after));
    spring.publishEvent(new DomainEvent(type, entity, entityId, before, after, actor, role));
  }

  private String writeJson(Map<String,?> m) {
    if (m == null) return null;
    try { return json.writeValueAsString(m); }
    catch (JsonProcessingException e) { return "{}"; }
  }
}
