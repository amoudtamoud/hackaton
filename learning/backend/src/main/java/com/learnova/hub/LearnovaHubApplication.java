package com.learnova.hub;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableAsync;

@SpringBootApplication
@EnableAsync
public class LearnovaHubApplication {
  public static void main(String[] args) {
    SpringApplication.run(LearnovaHubApplication.class, args);
  }
}
