package com.learnova.hub.event;

import java.util.Map;

public record DomainEvent(
    String type,
    String entity,
    String entityId,
    Map<String,?> before,
    Map<String,?> after,
    String actor,
    String role
) {}
