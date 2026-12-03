#pragma once

#include "CoreMinimal.h"
#include "ZoneCommandState.generated.h"

UENUM()
enum class EZoneCommandResult : uint8
{
    Moved,
    OutsidePath,
    NotAdjacent,
    SupplyUsed,
    UnknownTarget,
    IneligibleTarget,
    TargetOutOfReach,
    NoSupplies,
};

class FZoneCommandState
{
public:
    EZoneCommandResult MoveTo(int32 Destination);
    EZoneCommandResult UseSupply(FName Target);

    int32 GetPosition() const { return Position; }
    int32 GetSupplies() const { return Supplies; }

private:
    int32 Position = 0;
    int32 Supplies = 1;
};
