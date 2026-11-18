Feature: The intake flow

  The everyday path through the review page, from a pasted inquiry to a record a
  human can check, correct and ask about before approving it.

  Scenario: A sample intake becomes an editable, screened record
    Given the reviewer loads the sample "Family — divorce & custody (complete)"
    When the reviewer processes the intake
    Then the client name field reads "Priya Menon"
    And the email field reads "priya.menon@example.com"
    And the verdict reads "No conflict found"
    And the draft reply is shown for editing
    And "opposing_party" is listed as missing

  Scenario: The process button waits for intake text
    Given the reviewer opens the intake page
    Then the process button is disabled

  Scenario: A failed extraction is reported, not hidden
    Given the extraction service will fail
    And the reviewer loads the sample "Family — divorce & custody (complete)"
    When the reviewer processes the intake
    Then an error says "The model declined this intake"

  Scenario: Reviewer flags and remembered details are shown
    Given the reviewer loads the sample "Family — divorce & custody (complete)"
    And the reviewer agent will flag the phone number
    And the client's email was remembered from an earlier approved matter
    When the reviewer processes the intake
    Then a reviewer warning about "client_phone" is shown
    And the page says the email came from matter "LF-earlier01"

  Scenario: Follow-up questions carry the earlier turns
    Given the reviewer loads the sample "Family — divorce & custody (complete)"
    When the reviewer processes the intake
    And the reviewer asks "Who is the client?"
    And the reviewer asks "What did I just ask?"
    Then the second question was sent with 2 earlier turns
    And both answers are shown

  Scenario: The page fits the screen without sideways scrolling
    Given the reviewer loads the sample "Family — divorce & custody (complete)"
    When the reviewer processes the intake
    Then the page does not scroll sideways
