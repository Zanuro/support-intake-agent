# Design for Testability

## Deep Modules
Depth guidance has one home: `.agents/skills/python-design-patterns/SKILL.md` § *Deep modules* (definition, worked example, depth check). Short version: small interface + deep implementation; avoid shallow modules. Not redocumented here.

## Interface Design Principles
Good interfaces make testing natural:

1. **Accept dependencies, don't create them**
   - Provide external dependencies (e.g., API clients, database connections) via constructor or parameters.

2. **Return results, don't just produce side effects**
   - Pure functions are easiest to test.
   - If a function must produce side effects, try to make the side effects verifiable via other public methods.

3. **Small surface area**
   - Fewer methods = fewer tests needed.
   - Fewer parameters = simpler test setup.

### Example (Pseudo-code)
```
// Hard to test
class EmailService {
  sendWelcome(userId) {
    const user = db.query(userId); // Hardcoded dependency
    smtp.send(user.email, "Welcome!"); // Hardcoded dependency
  }
}

// Testable
class EmailService {
  constructor(userRepository, mailClient) {
    this.userRepo = userRepository;
    this.mailClient = mailClient;
  }
  
  sendWelcome(userId) {
    const user = this.userRepo.find(userId);
    this.mailClient.send(user.email, "Welcome!");
  }
}
```
