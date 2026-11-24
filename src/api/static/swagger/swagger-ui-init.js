/* Swagger UI boots from this file rather than from an inline <script>, so the
   Content-Security-Policy can keep refusing inline code on every page. */
(function () {
  window.addEventListener("DOMContentLoaded", function () {
    window.ui = SwaggerUIBundle({
      url: "/api/openapi.json",
      dom_id: "#swagger-ui",
      deepLinking: true,
      presets: [SwaggerUIBundle.presets.apis],
      layout: "BaseLayout"
    });
  });
})();
