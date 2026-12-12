package com.klx.hub;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableAsync;

@SpringBootApplication
@EnableAsync
public class KlxHubApplication {
  public static void main(String[] args) {
    SpringApplication.run(KlxHubApplication.class, args);
  }
}
