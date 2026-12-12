package com.learnova.hub.security;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import jakarta.annotation.PostConstruct;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.crypto.SecretKey;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Date;

@Component
public class JwtService {

  @Value("${learnova.security.jwt-secret}") private String secret;
  @Value("${learnova.security.jwt-ttl-minutes:480}") private long ttlMinutes;

  private SecretKey key;

  @PostConstruct
  void init() {
    byte[] raw = secret.getBytes(StandardCharsets.UTF_8);
    if (raw.length < 32) {
      // pad to 32 bytes
      byte[] p = new byte[32];
      System.arraycopy(raw, 0, p, 0, Math.min(raw.length, 32));
      raw = p;
    }
    key = Keys.hmacShaKeyFor(raw);
  }

  public String issue(Session s) {
    long now = System.currentTimeMillis();
    return Jwts.builder()
        .subject(s.email())
        .claim("role", s.role().name())
        .claim("code", s.personCode())
        .issuedAt(new Date(now))
        .expiration(new Date(now + Duration.ofMinutes(ttlMinutes).toMillis()))
        .signWith(key)
        .compact();
  }

  public Session parse(String token) {
    Claims c = Jwts.parser().verifyWith(key).build().parseSignedClaims(token).getPayload();
    return new Session(c.getSubject(), Role.valueOf(c.get("role", String.class)), c.get("code", String.class));
  }
}
