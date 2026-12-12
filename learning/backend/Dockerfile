# ---------- build stage ----------
FROM eclipse-temurin:25-jdk-alpine AS build
WORKDIR /src

# cache deps
COPY .mvn/ .mvn/
COPY mvnw pom.xml ./
RUN chmod +x mvnw && ./mvnw -B -ntp dependency:go-offline

# compile + test + package
COPY src/ src/
RUN ./mvnw -B -ntp package -DskipTests
RUN java -Djarmode=layertools -jar target/*.jar extract --destination target/extracted

# ---------- runtime stage ----------
FROM eclipse-temurin:25-jre-alpine

# non-root
RUN addgroup -S learnova && adduser -S learnova -G learnova
USER learnova
WORKDIR /app

COPY --from=build --chown=learnova:learnova /src/target/extracted/dependencies/        ./
COPY --from=build --chown=learnova:learnova /src/target/extracted/spring-boot-loader/  ./
COPY --from=build --chown=learnova:learnova /src/target/extracted/snapshot-dependencies/ ./
COPY --from=build --chown=learnova:learnova /src/target/extracted/application/          ./

EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
  CMD wget -qO- http://localhost:8080/api/health || exit 1

ENTRYPOINT ["java", "org.springframework.boot.loader.launch.JarLauncher"]
