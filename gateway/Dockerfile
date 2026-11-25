FROM eclipse-temurin:21-jdk AS build
WORKDIR /src
COPY .mvn .mvn
COPY mvnw pom.xml ./
RUN ./mvnw -q dependency:go-offline
COPY src src
RUN ./mvnw -q package -DskipTests

FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --from=build /src/target/gateway-*.jar app.jar
EXPOSE 8080
# The policy level has no default: run with -e TOLLGATE_POLICY_LEVEL=L0 (or L1..L3).
ENTRYPOINT ["java", "-jar", "app.jar"]
