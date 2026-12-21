PRIVACY_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Privacy Policy &mdash; LIC Bima Sakhi Assistant</title>
<style>
  :root {
    --bg: #fbfaf8;
    --surface: #ffffff;
    --fg: #1f1d1a;
    --muted: #5d5850;
    --rule: #e5e0d8;
    --accent: #0a5c3e;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #16150f;
      --surface: #1f1e17;
      --fg: #f0ece4;
      --muted: #a8a299;
      --rule: #322f26;
      --accent: #5fc79b;
      color-scheme: dark;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--fg);
    font: 16px/1.65 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }
  .wrap {
    max-width: 44rem;
    margin: 0 auto;
    padding: 3rem max(1rem, env(safe-area-inset-left, 0px)) 4rem;
  }
  header { border-bottom: 2px solid var(--accent); padding-bottom: 1.25rem; margin-bottom: 2rem; }
  h1 { font-size: 1.75rem; margin: 0 0 .4rem; text-wrap: balance; }
  .sub { color: var(--muted); font-size: .9rem; margin: 0; }
  h2 {
    font-size: 1.05rem;
    margin: 2.25rem 0 .6rem;
    color: var(--accent);
    text-wrap: balance;
  }
  p, li { color: var(--fg); }
  ul { padding-left: 1.2rem; }
  li { margin-bottom: .35rem; }
  .card {
    background: var(--surface);
    border: 1px solid var(--rule);
    border-radius: 8px;
    padding: 1rem 1.25rem;
    margin-top: 1rem;
  }
  footer {
    margin-top: 3rem;
    padding-top: 1.25rem;
    border-top: 1px solid var(--rule);
    color: var(--muted);
    font-size: .85rem;
  }
  code {
    background: var(--surface);
    border: 1px solid var(--rule);
    border-radius: 4px;
    padding: .1rem .35rem;
    font-size: .9em;
  }
</style>
</head>
<body>
<div class="wrap">

<header>
  <h1>Privacy Policy</h1>
  <p class="sub">LIC Bima Sakhi Assistant &mdash; WhatsApp Recruitment Service</p>
  <p class="sub">Last updated: 20 December 2026</p>
</header>

<p>
  This policy explains what information the LIC Bima Sakhi Assistant collects when you
  message it on WhatsApp, why we collect it, and what control you have over it. The service
  helps women in India learn about and apply for the LIC Bima Sakhi insurance advisor programme.
</p>

<h2>Information we collect</h2>
<p>We collect only what you tell the assistant during a conversation:</p>
<ul>
  <li>Your WhatsApp phone number, which WhatsApp provides automatically when you message us</li>
  <li>Your name, as you type it</li>
  <li>Your district or city</li>
  <li>Whether you meet the programme's age and education requirements</li>
  <li>Your answers about availability and interest in the role</li>
</ul>
<p>
  We do not collect your Aadhaar number, PAN, bank details, or any payment information.
  The assistant will never ask you for them. If someone claiming to represent this service
  asks for such details, treat it as fraud and do not respond.
</p>

<h2>Why we collect it</h2>
<p>
  Your answers are used for one purpose: to assess whether you are eligible for the Bima Sakhi
  programme and to let an LIC development officer contact you about joining. We do not sell
  your information, rent it, or share it with advertisers.
</p>

<h2>Where your information is stored</h2>
<p>
  Responses are recorded in a private Google Sheet accessible only to the LIC agent operating
  this service. Conversation state is held temporarily in a Redis database so the assistant can
  remember where you are in a conversation. Message delivery runs through the WhatsApp Business
  Platform operated by Meta.
</p>
<div class="card">
  <strong>Third parties involved:</strong>
  <ul style="margin-bottom:0">
    <li><strong>Meta Platforms</strong> &mdash; delivers WhatsApp messages and serves the
        advertisements that may have brought you here</li>
    <li><strong>Google</strong> &mdash; stores lead records in Google Sheets</li>
    <li><strong>Upstash</strong> &mdash; stores short-lived conversation state</li>
  </ul>
</div>

<h2>How long we keep it</h2>
<p>
  Lead records are retained for up to 24 months so that follow-up conversations make sense,
  then deleted. Temporary conversation state expires within 24 hours of your last message.
</p>

<h2>Your rights</h2>
<p>You may, at any time:</p>
<ul>
  <li>Ask what information we hold about you</li>
  <li>Ask us to correct anything that is wrong</li>
  <li>Ask us to delete your record entirely</li>
  <li>Stop receiving messages by sending <code>STOP</code> to the assistant</li>
</ul>
<p>
  To make any of these requests, message the assistant on WhatsApp or email us using the
  details under Contact below. We respond within 30 days.
</p>

<h2>Children</h2>
<p>
  The Bima Sakhi programme is open to women aged 18 and above. This service is not intended
  for anyone under 18, and we do not knowingly keep information from them.
</p>

<h2>Security</h2>
<p>
  Connections to the service are encrypted in transit. Access to stored records is limited to
  the LIC agent operating the service. No system is perfectly secure, so we ask that you do not
  send sensitive documents or financial details over WhatsApp.
</p>

<h2>Changes to this policy</h2>
<p>
  If this policy changes, the revised version will appear on this page with a new date at the
  top. Continuing to use the assistant after a change means you accept the revised policy.
</p>

<h2>Contact</h2>
<div class="card">
  <p style="margin:0">
    <strong>LIC Bima Sakhi Assistant</strong><br>
    WhatsApp: +91 72064 20223<br>
    Email: <a href="mailto:vikasgarglic@gmail.com" style="color:var(--accent)">vikasgarglic@gmail.com</a>
  </p>
  <p style="margin:.6rem 0 0; color:var(--muted); font-size:.9rem">
    Contact us by either route for any question about your information, including requests
    to see, correct, or delete it.
  </p>
</div>

<footer>
  This service is operated by an independent LIC agent. It is not an official website of
  Life Insurance Corporation of India.
</footer>

</div>
</body>
</html>
"""
