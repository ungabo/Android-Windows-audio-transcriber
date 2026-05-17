<?php
require __DIR__ . '/config.php';

function relay_json($status, $payload) {
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode($payload, JSON_PRETTY_PRINT);
    exit;
}

function header_value($name) {
    $key = 'HTTP_' . strtoupper(str_replace('-', '_', $name));
    return $_SERVER[$key] ?? '';
}

if (!extension_loaded('curl')) {
    relay_json(500, ['ok' => false, 'error' => 'PHP cURL is not enabled in WAMP. Enable curl or use the Apache reverse-proxy config.']);
}

$expectedToken = trim(TRANSCRIBER_TOKEN);
if ($expectedToken !== '') {
    $providedToken = trim(header_value('X-Transcriber-Token'));
    if ($providedToken === '' && isset($_GET['token'])) {
        $providedToken = trim((string)$_GET['token']);
    }
    if (!hash_equals($expectedToken, $providedToken)) {
        relay_json(401, ['ok' => false, 'error' => 'Invalid relay token.']);
    }
}

$requestPath = parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH) ?: '/';
$scriptName = $_SERVER['SCRIPT_NAME'] ?? '';
$scriptDir = rtrim(str_replace('\\', '/', dirname($scriptName)), '/');
$scriptPath = str_replace('\\', '/', $scriptName);

if ($scriptPath !== '' && strpos($requestPath, $scriptPath) === 0) {
    $path = substr($requestPath, strlen($scriptPath));
} elseif ($scriptDir !== '' && $scriptDir !== '/' && strpos($requestPath, $scriptDir) === 0) {
    $path = substr($requestPath, strlen($scriptDir));
} else {
    $path = $requestPath;
}

$path = '/' . ltrim($path, '/');
if ($path === '/') {
    $path = '/';
}

if (!preg_match('#^/(api/health|api/transcribe|api/jobs(?:/[A-Za-z0-9_-]+)?|)$#', $path)) {
    relay_json(404, ['ok' => false, 'error' => 'Relay path is not allowed.']);
}

$query = $_SERVER['QUERY_STRING'] ?? '';
$targetUrl = rtrim(TRANSCRIBER_TARGET, '/') . $path . ($query !== '' ? '?' . $query : '');
$method = strtoupper($_SERVER['REQUEST_METHOD'] ?? 'GET');

$headers = ['User-Agent: AudioTranscriberWampRelay/1.0'];
$contentType = $_SERVER['CONTENT_TYPE'] ?? '';
if ($contentType !== '') {
    $headers[] = 'Content-Type: ' . $contentType;
}
$fileName = header_value('X-File-Name');
if ($fileName !== '') {
    $headers[] = 'X-File-Name: ' . $fileName;
}

$curl = curl_init($targetUrl);
curl_setopt($curl, CURLOPT_RETURNTRANSFER, true);
curl_setopt($curl, CURLOPT_HEADER, true);
curl_setopt($curl, CURLOPT_CUSTOMREQUEST, $method);
curl_setopt($curl, CURLOPT_HTTPHEADER, $headers);
curl_setopt($curl, CURLOPT_CONNECTTIMEOUT, 5);
curl_setopt($curl, CURLOPT_TIMEOUT, 3600);

if ($method === 'POST') {
    curl_setopt($curl, CURLOPT_POST, true);
    curl_setopt($curl, CURLOPT_POSTFIELDS, file_get_contents('php://input'));
}

$response = curl_exec($curl);
if ($response === false) {
    $message = curl_error($curl);
    curl_close($curl);
    relay_json(502, ['ok' => false, 'error' => 'Could not reach local transcription service: ' . $message]);
}

$status = curl_getinfo($curl, CURLINFO_RESPONSE_CODE) ?: 502;
$headerSize = curl_getinfo($curl, CURLINFO_HEADER_SIZE) ?: 0;
$body = substr($response, $headerSize);
$contentType = curl_getinfo($curl, CURLINFO_CONTENT_TYPE) ?: 'application/json; charset=utf-8';
curl_close($curl);

http_response_code($status);
header('Content-Type: ' . $contentType);
header('Cache-Control: no-store');
echo $body;
