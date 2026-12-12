package com.learnova.hub.api;

import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
public class HealthController {

  @GetMapping("/api/health")
  public Map<String,Object> health() { return Map.of("status", "ok"); }
}
