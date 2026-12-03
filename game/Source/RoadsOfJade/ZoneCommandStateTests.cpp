#include "ZoneCommandState.h"

#if WITH_DEV_AUTOMATION_TESTS

#include "Misc/AutomationTest.h"

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FZoneCommandStateTest, "RoadsOfJade.ZoneCommands.StateTransitions",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FZoneCommandStateTest::RunTest(const FString& Parameters)
{
    const FName PracticePost(TEXT("PracticePost"));
    const FName DecorativePost(TEXT("DecorativePost"));
    FZoneCommandState Player;
    FZoneCommandState OtherPlayer;

    const auto Check = [this, &Player](const TCHAR* Case, EZoneCommandResult Actual,
        EZoneCommandResult Expected, int32 Position, int32 Supplies)
    {
        TestEqual(FString::Printf(TEXT("%s result"), Case), Actual, Expected);
        TestEqual(FString::Printf(TEXT("%s position"), Case), Player.GetPosition(), Position);
        TestEqual(FString::Printf(TEXT("%s supplies"), Case), Player.GetSupplies(), Supplies);
    };

    Check(TEXT("Path lower bound"), Player.MoveTo(-1), EZoneCommandResult::OutsidePath, 0, 1);
    Check(TEXT("Path upper bound"), Player.MoveTo(4), EZoneCommandResult::OutsidePath, 0, 1);
    Check(TEXT("Non-adjacent destination"), Player.MoveTo(3), EZoneCommandResult::NotAdjacent, 0, 1);
    Check(TEXT("Out of reach"), Player.UseSupply(PracticePost), EZoneCommandResult::TargetOutOfReach, 0, 1);
    Check(TEXT("Adjacent destination"), Player.MoveTo(1), EZoneCommandResult::Moved, 1, 1);
    Check(TEXT("Ineligible target"), Player.UseSupply(DecorativePost), EZoneCommandResult::IneligibleTarget, 1, 1);
    Check(TEXT("Unknown target"), Player.UseSupply(NAME_None), EZoneCommandResult::UnknownTarget, 1, 1);
    Check(TEXT("Eligible target"), Player.UseSupply(PracticePost), EZoneCommandResult::SupplyUsed, 1, 0);
    Check(TEXT("Depleted supply"), Player.UseSupply(PracticePost), EZoneCommandResult::NoSupplies, 1, 0);
    Check(TEXT("Return to start"), Player.MoveTo(0), EZoneCommandResult::Moved, 0, 0);

    TestEqual(TEXT("Other player's position"), OtherPlayer.GetPosition(), 0);
    TestEqual(TEXT("Other player's supplies"), OtherPlayer.GetSupplies(), 1);
    return true;
}

#endif
