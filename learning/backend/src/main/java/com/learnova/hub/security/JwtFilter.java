package com.learnova.hub.security;

import io.jsonwebtoken.JwtException;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.util.List;

@Component
public class JwtFilter extends OncePerRequestFilter {

  private final JwtService jwt;

  public JwtFilter(JwtService jwt) { this.jwt = jwt; }

  @Override
  protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
      throws ServletException, IOException {
    String auth = req.getHeader("Authorization");
    if (auth != null && auth.startsWith("Bearer ")) {
      try {
        Session s = jwt.parse(auth.substring(7));
        var token = new UsernamePasswordAuthenticationToken(
            s, null, List.of(new SimpleGrantedAuthority("ROLE_" + s.role().name())));
        token.setDetails(s);
        SecurityContextHolder.getContext().setAuthentication(token);
      } catch (JwtException ignored) { /* 401 later */ }
    }
    chain.doFilter(req, res);
  }
}
