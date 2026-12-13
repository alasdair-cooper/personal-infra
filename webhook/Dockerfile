FROM mcr.microsoft.com/dotnet/sdk:10.0.405-noble AS build
RUN apt-get update && apt-get install -y --no-install-recommends clang zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY receiver.cs .
RUN dotnet publish receiver.cs -c Release -o /out

FROM mcr.microsoft.com/dotnet/runtime-deps:10.0-noble-chiseled
WORKDIR /app
COPY --from=build /out/receiver .
ENV ASPNETCORE_URLS=http://0.0.0.0:8080
USER 65534:65534
ENTRYPOINT ["/app/receiver"]
