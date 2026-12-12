package com.learnova.hub.event;

import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/**
 * §5.11 manager reminder: an in-app notification to selected active direct reports. Every
 * recipient is checked before any reminder is sent, so a request outside the team sends nothing.
 * Each reminder is an audited event.
 */
@RestController
@RequestMapping("/api/reminders")
public class ReminderController {

  private static final int MAX_RECIPIENTS = 500;

  private final ScopeService scope;
  private final DomainEventPublisher events;

  public ReminderController(ScopeService scope, DomainEventPublisher events) {
    this.scope = scope; this.events = events;
  }

  public record ReminderBody(List<String> emails) {}

  @PostMapping
  public Map<String, Object> send(@RequestBody ReminderBody body) {
    scope.requireRole(Role.Manager);
    Session s = scope.currentSession();
    if (body == null || body.emails() == null || body.emails().isEmpty()) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "no recipient");
    }
    Set<String> recipients = new LinkedHashSet<>();
    for (String email : body.emails()) {
      if (email == null || email.isBlank()) continue;
      recipients.add(email.trim());
    }
    if (recipients.isEmpty() || recipients.size() > MAX_RECIPIENTS) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "1 to " + MAX_RECIPIENTS + " recipients");
    }
    for (String email : recipients) {
      if (email.equalsIgnoreCase(s.email())) {
        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "a reminder goes to a direct report");
      }
      scope.requirePersonScope(email);   // 403 for anyone outside the active direct reports
    }
    for (String email : recipients) {
      events.publish("manager.reminder", "reminder", UUID.randomUUID().toString(),
          null, Map.of("recipient", email), s.email(), s.role().name());
    }
    return Map.of("sent", recipients.size());
  }
}
