package com.learnova.hub.security;

/** The single-role, single-person context for one demo session. §5.12. */
public record Session(String email, Role role, String personCode) {}
