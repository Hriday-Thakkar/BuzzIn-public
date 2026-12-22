"""
AI quiz authoring (docs/plans/ai-quiz-authoring.md).

Turns source text into a DRAFT quiz in Buzzer's game JSON format using a provider
(`mock` or Gemini on Vertex AI). The draft is never stored as a game here: saving goes
through the existing import path. Entry points are `service.generate_draft` and
`service.regenerate_question`.
"""
