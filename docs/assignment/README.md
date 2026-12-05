# Core Engineer Assignment (source brief)

The original brief is [`core-engineer-assignment.pdf`](core-engineer-assignment.pdf). The text below is
a faithful transcription so agents and reviewers can grep it. [`../SCOPE.md`](../SCOPE.md) turns it into
a checklist, and [`../../.prds/001-intake-agent-foundation.md`](../../.prds/001-intake-agent-foundation.md)
turns it into a plan.

---

## Objective

This assignment tests key skills desired for this position, including:

- LLM integration and prompt engineering
- Data extraction and structured output
- Conversation flow management
- Error handling and edge cases
- Code quality and testing
- System design and scalability considerations
- Optional RAG implementation

## Intelligent Conversational Agent

### Overview

Create a conversational AI system that simulates an intelligent agent for a fictional business. The
bot should conduct short interviews with customers to gather information and provide appropriate
responses. The agent function can be customer support, scheduling agent, or any other function that
requires obtaining some information from the customer.

### Core Requirements

1. **Conversational Flow**
   - Implement a bot that can engage in natural conversation with users
   - Bot should collect specific information. For example, for a customer support agent, the agent
     would collect information about customer issues including: order number, problem category,
     problem description, and urgency level
   - Extract and validate this information into a structured format
   - Handle basic error cases and invalid inputs gracefully
   - Maintain conversation context throughout the interaction
2. **Data Extraction & Storage**
   - Store conversations and extracted data in a structured format (JSON)
   - Implement basic data validation for collected information
   - Generate a summary of the conversation with extracted key points
3. **Technical Requirements**
   - Use Python for implementation
   - Implement proper error handling
   - Use the LLM of your choice, considering the use case
   - Use the conversational AI platform/model of your choice for text transcription and TTS

### Bonus Features (Optional)

- Implement RAG using a provided knowledge base. For example, for a customer support agent, knowledge
  of common customer issues
- Add sentiment analysis to detect customer frustration
- Implement multi-turn conversation memory
- Add support for multiple languages

### Deliverables

1. Source code in a Git repository
2. README with:
   - Setup instructions
   - System architecture overview
   - Explanation of key design decisions
   - Description of potential improvements
3. URL to demo video of sample conversations demonstrating the bot's capabilities

### Time Expectation

- 4–6 hours for core requirements
- Additional time for bonus features

---

## Reading notes (ours, not the brief's)

| Brief says | What it implies for the design |
|---|---|
| "short interviews … gather information" | A goal-directed form-filling dialogue, not open chat. Code must know when the form is complete. |
| "extract **and validate** … structured format" | Validation is graded on its own. It belongs in deterministic code, not in the prompt. |
| "handle invalid inputs gracefully" | Every rejected value needs a reason the agent can say back ("order numbers look like NG-123456"). |
| "maintain conversation context" | Corrections overwrite earlier values; the agent never re-asks for something it already has. |
| "store conversations **and** extracted data" | The stored record holds the transcript as well as the ticket. |
| "summary … with extracted key points" | A separate end-of-conversation step with its own output schema. |
| "LLM of your choice, **considering the use case**" | Model choice needs a written rationale (latency for voice, cost per conversation, quality). |
| "platform/model of your choice for transcription and TTS" | Voice is a **core** requirement, not a bonus. |
| "system design and scalability considerations" | README must explain how this grows (concurrency, storage, observability), even if not built. |
| "multi-turn conversation memory" (bonus) | Read as *cross-session* memory, since in-session context is already core. |
