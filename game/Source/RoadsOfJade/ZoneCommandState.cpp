#include "ZoneCommandState.h"

namespace
{
constexpr int32 FirstPosition = 0;
constexpr int32 LastPosition = 3;
constexpr int32 PracticePostPosition = 1;
}

EZoneCommandResult FZoneCommandState::MoveTo(int32 Destination)
{
    if (Destination < FirstPosition || Destination > LastPosition)
    {
        return EZoneCommandResult::OutsidePath;
    }
    if (FMath::Abs(Position - Destination) != 1)
    {
        return EZoneCommandResult::NotAdjacent;
    }

    Position = Destination;
    return EZoneCommandResult::Moved;
}

EZoneCommandResult FZoneCommandState::UseSupply(FName Target)
{
    static const FName PracticePost(TEXT("PracticePost"));
    static const FName DecorativePost(TEXT("DecorativePost"));

    if (Target == DecorativePost)
    {
        return EZoneCommandResult::IneligibleTarget;
    }
    if (Target != PracticePost)
    {
        return EZoneCommandResult::UnknownTarget;
    }
    if (Position != PracticePostPosition)
    {
        return EZoneCommandResult::TargetOutOfReach;
    }
    if (Supplies == 0)
    {
        return EZoneCommandResult::NoSupplies;
    }

    --Supplies;
    return EZoneCommandResult::SupplyUsed;
}
