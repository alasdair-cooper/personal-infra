#:sdk Microsoft.NET.Sdk.Web
#:property TargetFramework=net10.0
#:property PublishAot=true
#:property InvariantGlobalization=true

using System.Buffers.Text;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.AspNetCore.Http.Features;

const int maxBody = 256 * 1024;
const string repository = "/repos/alasdair-cooper/personal-infra";
const string endpoint = "/_deploy/github";

var builder = WebApplication.CreateSlimBuilder(args);
builder.WebHost.ConfigureKestrel(server => server.Limits.MaxRequestBodySize = maxBody);
var app = builder.Build();

using var catalog = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "catalog.json")));
using var keys = JsonDocument.Parse(Convert.FromBase64String(Env("PUBLICATION_WEBHOOK_SECRETS_B64") ?? "e30="));
var signing = new List<(string App, string Repository, byte[] Secret)>();
foreach (var entry in catalog.RootElement.EnumerateObject())
{
    var secret = Field(keys.RootElement, entry.Name);
    if (string.IsNullOrEmpty(secret) && Field(entry.Value, "webhook_secret_env") is { } variable)
        secret = Env(variable);
    if (!string.IsNullOrEmpty(secret))
        signing.Add((entry.Name, Field(entry.Value, "repository") ?? $"alasdair-cooper/{entry.Name}", Encoding.UTF8.GetBytes(secret)));
}

using var github = new GitHubApp(repository);
app.MapPost(endpoint, async (HttpContext context) =>
{
    var request = context.Request;
    if (context.Features.Get<IHttpRequestFeature>()?.RawTarget != endpoint)
        return Results.NotFound();
    if (request.ContentLength is not long length)
        return Results.StatusCode(411);
    if (length <= 0 || length > maxBody)
        return Results.StatusCode(413);

    var body = new byte[(int)length];
    using (var timeout = CancellationTokenSource.CreateLinkedTokenSource(context.RequestAborted))
    {
        timeout.CancelAfter(TimeSpan.FromSeconds(5));
        try
        {
            await request.Body.ReadExactlyAsync(body, timeout.Token);
        }
        catch (OperationCanceledException) when (!context.RequestAborted.IsCancellationRequested)
        {
            return Results.StatusCode(408);
        }
        catch (BadHttpRequestException error)
        {
            return Results.StatusCode(error.StatusCode);
        }
        catch (EndOfStreamException)
        {
            return Results.BadRequest();
        }
    }

    var provided = Encoding.UTF8.GetBytes(request.Headers["X-Hub-Signature-256"].ToString());
    foreach (var (name, source, secret) in signing)
    {
        var expected = Encoding.ASCII.GetBytes("sha256=" + Convert.ToHexStringLower(HMACSHA256.HashData(secret, body)));
        if (!CryptographicOperations.FixedTimeEquals(expected, provided))
            continue;
        if (request.Headers["X-GitHub-Event"].ToString() != "workflow_run")
            return Results.NoContent();

        try
        {
            using var delivery = JsonDocument.Parse(body);
            var payload = delivery.RootElement;
            var run = Property(payload, "workflow_run");
            if (Field(payload, "action") != "completed" ||
                Field(Property(payload, "repository"), "full_name") != source ||
                Field(run, "path") != ".github/workflows/image.yml" ||
                Field(run, "head_branch") != "main" ||
                Field(Property(run, "head_repository"), "full_name") != source ||
                Field(run, "event") is not ("push" or "workflow_dispatch") ||
                Field(run, "conclusion") != "success")
                return Results.NoContent();
        }
        catch (JsonException)
        {
            return Results.BadRequest();
        }

        try
        {
            await github.Dispatch(name, context.RequestAborted);
            return Results.NoContent();
        }
        catch (Exception error) when (!context.RequestAborted.IsCancellationRequested &&
            error is HttpRequestException or OperationCanceledException or JsonException or CryptographicException)
        {
            app.Logger.LogError(error, "GitHub dispatch failed for {App}", name);
            return Results.StatusCode(502);
        }
    }
    return Results.StatusCode(403);
});

await app.RunAsync();

static string? Env(string name) => Environment.GetEnvironmentVariable(name);
static JsonElement Property(JsonElement value, string name) =>
    value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var property) ? property : default;
static string? Field(JsonElement value, string name) =>
    Property(value, name) is { ValueKind: JsonValueKind.String } property ? property.GetString() : null;

sealed class GitHubApp(string repository) : IDisposable
{
    private readonly string appId = Required("PUBLICATION_APP_ID");
    private readonly RSA key = LoadKey();
    private readonly HttpClient client = new()
    {
        BaseAddress = new Uri("https://api.github.com"),
        Timeout = TimeSpan.FromSeconds(3)
    };
    private readonly SemaphoreSlim gate = new(1);
    private long? installationId = ReadInstallationId();
    private InstallationToken? cached;

    public async Task Dispatch(string app, CancellationToken cancellation)
    {
        var accessToken = await GetToken(cancellation);
        using var response = await Send($"{repository}/actions/workflows/migrate-app.yml/dispatches", accessToken,
            JsonContent.Create(new DispatchRequest("main", new(app, "latest")), WireJson.Default.DispatchRequest), cancellation);
    }

    private async Task<string> GetToken(CancellationToken cancellation)
    {
        await gate.WaitAsync(cancellation);
        try
        {
            if (cached is { } token && token.ExpiresAt > DateTimeOffset.UtcNow.AddMinutes(1))
                return token.Token;

            var now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
            var claims = JsonSerializer.SerializeToUtf8Bytes(new JwtClaims(appId, now - 60, now + 480), WireJson.Default.JwtClaims);
            var jwt = $"{Base64Url.EncodeToString("""{"alg":"RS256","typ":"JWT"}"""u8)}.{Base64Url.EncodeToString(claims)}";
            var signature = key.SignData(Encoding.ASCII.GetBytes(jwt), HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1);
            jwt += "." + Base64Url.EncodeToString(signature);

            if (installationId is null)
            {
                using var response = await Send(repository + "/installation", jwt, null, cancellation);
                var installation = await response.Content.ReadFromJsonAsync(WireJson.Default.Installation, cancellation);
                installationId = installation?.Id ?? throw new JsonException("Missing GitHub installation");
            }

            using var credentials = await Send($"/app/installations/{installationId}/access_tokens", jwt,
                new StringContent("""{"repositories":["personal-infra"],"permissions":{"actions":"write"}}""", Encoding.UTF8, "application/json"),
                cancellation);
            cached = await credentials.Content.ReadFromJsonAsync(WireJson.Default.InstallationToken, cancellation)
                ?? throw new JsonException("Missing GitHub credentials");
            return cached.Token;
        }
        finally
        {
            gate.Release();
        }
    }

    private async Task<HttpResponseMessage> Send(string path, string token, HttpContent? content, CancellationToken cancellation)
    {
        using var request = new HttpRequestMessage(content is null ? HttpMethod.Get : HttpMethod.Post, path) { Content = content };
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token);
        request.Headers.Accept.ParseAdd("application/vnd.github+json");
        request.Headers.UserAgent.ParseAdd("personal-infra-webhook");
        var response = await client.SendAsync(request, cancellation);
        if (response.IsSuccessStatusCode)
            return response;
        var status = response.StatusCode;
        response.Dispose();
        throw new HttpRequestException($"GitHub returned HTTP {(int)status}", null, status);
    }

    private static string Required(string name) => Environment.GetEnvironmentVariable(name) is { Length: > 0 } value
        ? value : throw new InvalidOperationException($"{name} is required");

    private static long? ReadInstallationId() =>
        Environment.GetEnvironmentVariable("PUBLICATION_APP_INSTALLATION_ID") is { Length: > 0 } value ? long.Parse(value) : null;

    private static RSA LoadKey()
    {
        var rsa = RSA.Create();
        rsa.ImportFromPem(Encoding.UTF8.GetString(Convert.FromBase64String(Required("PUBLICATION_APP_PRIVATE_KEY_B64"))));
        return rsa;
    }

    public void Dispose()
    {
        client.Dispose();
        key.Dispose();
        gate.Dispose();
    }
}

internal sealed record JwtClaims(string Iss, long Iat, long Exp);
internal sealed record Installation(long Id);
internal sealed record InstallationToken(string Token, DateTimeOffset ExpiresAt);
internal sealed record DispatchRequest(string Ref, DispatchInputs Inputs);
internal sealed record DispatchInputs(string App, string Digest);

[JsonSourceGenerationOptions(
    PropertyNamingPolicy = JsonKnownNamingPolicy.SnakeCaseLower,
    RespectRequiredConstructorParameters = true,
    RespectNullableAnnotations = true)]
[JsonSerializable(typeof(JwtClaims))]
[JsonSerializable(typeof(Installation))]
[JsonSerializable(typeof(InstallationToken))]
[JsonSerializable(typeof(DispatchRequest))]
internal sealed partial class WireJson : JsonSerializerContext;
